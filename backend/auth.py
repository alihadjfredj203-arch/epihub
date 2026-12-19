import sqlite3
import time

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from . import accounts, recovery
from .db import db, write_transaction
from .security import issue_session, login_required, require_current_user, reserve_login_attempt

bp = Blueprint("auth", __name__)


@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user is not None:
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        return render_template("auth.html", mode="register", values={})

    try:
        fields = accounts.profile_fields(request.form)
        encoded = accounts.password_hash(request.form.get("password", ""))
        with write_transaction():
            accounts.insert_user(fields, encoded)
    except accounts.InvalidAccount as error:
        return render_template("auth.html", mode="register", values=request.form, error=str(error)), 400
    except sqlite3.IntegrityError as error:
        if not accounts.is_duplicate_email(error):
            raise
        return render_template("auth.html", mode="register", values=request.form,
                               error="An account already uses this email address."), 409
    return redirect(url_for("auth.login", registered=1), code=303)


@bp.errorhandler(403)
def forbidden(error):
    if request.endpoint == "auth.login" and request.method == "POST":
        # Discard the rejected POST. A fresh GET uses the browser's current
        # cookie, including one set by a concurrent login in another tab.
        return redirect(url_for("auth.login", retry=1), code=303)
    return render_template("error.html", error=error), 403


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        notice = "Account created. You can now log in." if request.args.get("registered") else None
        if request.args.get("reset") == "1":
            notice = "Password reset successfully. Log in with your new password."
        if request.args.get("retry") == "1":
            notice = ("We refreshed your login form. Please sign in again. If this keeps happening, "
                      "open EPIHUB in your browser and allow cookies for this site.")
        return render_template("auth.html", mode="login", values={}, notice=notice)

    try:
        email = accounts.email_address(request.form.get("email", ""))
    except accounts.InvalidAccount:
        email = None
    retry = reserve_login_attempt(email)
    if retry:
        return render_template("auth.html", mode="login", values=request.form,
                               error="Too many login attempts. Try again later."), 429, {"Retry-After": str(retry)}

    candidate = db().execute(
        "SELECT id, password_hash, status FROM users WHERE email = ?", (email,),
    ).fetchone()
    encoded = candidate["password_hash"] if candidate else accounts.dummy_hash
    valid = accounts.matches_password(encoded, request.form.get("password", ""))
    if not valid or candidate is None or candidate["status"] != "ACTIVE":
        return render_template("auth.html", mode="login", values=request.form,
                               error="Invalid email or password."), 401

    with write_transaction() as connection:
        # Consume the form session once. Concurrent requests cannot reuse it to log in.
        consumed = connection.execute(
            "DELETE FROM sessions WHERE token_hash = ? AND user_id IS NULL AND expires_at > ?",
            (g.session["token_hash"], int(time.time())),
        )
        if consumed.rowcount != 1:
            abort(403)
        changed = connection.execute(
            """UPDATE users SET last_login = CURRENT_TIMESTAMP
               WHERE id = ? AND password_hash = ? AND status = 'ACTIVE'""",
            (candidate["id"], encoded),
        )
        if changed.rowcount != 1:
            abort(403)
        g.new_session = issue_session(connection, candidate["id"])
    return redirect(url_for("dashboard"), code=303)


@bp.post("/logout")
@login_required
def logout():
    with write_transaction() as connection:
        require_current_user(connection)
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (g.session["token_hash"],))
    g.clear_session = True
    return redirect(url_for("home"), code=303)


@bp.route("/forgot-password", methods=["GET", "POST"])
def forgot():
    if g.user:
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        return render_template("recovery.html", step=1)
    try:
        email = accounts.email_address(request.form.get("email", ""))
    except accounts.InvalidAccount as error:
        return render_template("recovery.html", step=1, error=str(error)), 400
    if not recovery.configured():
        return render_template("recovery.html", step=1,
                               error="Password recovery is temporarily unavailable. Please try later."), 503
    response = redirect(url_for("auth.verify_code"), code=303)
    recovery.send(email, response)
    return response


@bp.route("/forgot-password/verify", methods=["GET", "POST"])
def verify_code():
    row = recovery.current()
    if not row or row["verified_until"] or not recovery.configured():
        return redirect(url_for("auth.forgot"), code=303)
    error = None
    if request.method == "POST":
        if request.form.get("action") == "resend":
            response = redirect(url_for("auth.verify_code"), code=303)
            recovery.send(row["email"], response)
            return response
        if recovery.verify("".join(request.form.getlist("digit"))):
            return redirect(url_for("auth.reset_password"), code=303)
        error = "Invalid or expired code. Check the digits or request a new code."
    return render_template("recovery.html", step=2, error=error,
                           wait=max(0, row["resend_at"] - int(time.time()))), 400 if error else 200


@bp.route("/forgot-password/reset", methods=["GET", "POST"])
def reset_password():
    if not recovery.authorized(recovery.current()):
        return redirect(url_for("auth.forgot"), code=303)
    if request.method == "GET":
        return render_template("recovery.html", step=3)
    try:
        password = request.form.get("password", "")
        if password != request.form.get("confirmation"):
            raise accounts.InvalidAccount("Passwords did not match.")
        encoded = accounts.password_hash(password)
    except accounts.InvalidAccount as error:
        return render_template("recovery.html", step=3, error=str(error)), 400
    if not recovery.reset(encoded):
        return redirect(url_for("auth.forgot"), code=303)
    return redirect(url_for("auth.login", reset=1), code=303)
