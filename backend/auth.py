import sqlite3
import time

from flask import Blueprint, abort, g, redirect, render_template, request, url_for
from werkzeug.exceptions import BadRequest

from . import accounts, recovery
from .db import db, write_transaction
from .images import prepare_image
from .security import allowed_owner, login_required, require_current_user, reserve_login_attempt, start_login

bp = Blueprint("auth", __name__)


@bp.route("/register", methods=["GET", "POST"])
def register():
    if g.user is not None:
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        return render_template("auth.html", mode="register", values={})

    try:
        fields = accounts.profile_fields(request.form)
        try:
            card = prepare_image(request.files.get("student_card"))
        except BadRequest as error:
            raise accounts.InvalidAccount(error.description) from error
        encoded = confirmed_password_hash()
        with write_transaction() as connection:
            accounts.register_student(connection, fields, encoded, card)
    except accounts.InvalidAccount as error:
        return render_template("auth.html", mode="register", values=request.form, error=str(error)), 400
    except sqlite3.IntegrityError as error:
        if not accounts.is_duplicate_email(error):
            raise
        return render_template("auth.html", mode="register", values=request.form,
                               error="This email address is unavailable."), 409
    return redirect(url_for("auth.login", registered="pending"), code=303)


@bp.errorhandler(403)
def forbidden(error):
    if request.endpoint == "auth.login" and request.method == "POST":
        # Discard the rejected POST. A fresh GET uses the browser's current
        # cookie, including one set by a concurrent login in another tab.
        return redirect(url_for("auth.login", retry=1), code=303)
    return render_template("error.html", error=error), 403


def login_candidate(connection, email):
    user = connection.execute(
        """SELECT u.id, u.role, u.status, u.password_hash, a.user_id AS approved, a.id_hash
           FROM users u LEFT JOIN login_access a ON a.user_id = u.id WHERE u.email = ?""",
        (email,),
    ).fetchone()
    return allowed_owner(connection, user)


def access_error(user, portal, mode):
    if portal == "admin":
        if user["role"] == "SUPER_ADMIN" or (user["role"] == "ADMIN" and user["id_hash"]):
            return None
        return "Admin login is restricted to appointed administrators."
    if portal != "user" or mode not in ("id", "none"):
        return "Choose a login area and tell us if you have a student ID."
    if user["role"] == "SUPER_ADMIN" and not user["id_hash"]:
        if mode != "none":
            return "For the Super Admin account, choose No ID."
        return None
    if not user["approved"] or (user["role"] == "ADMIN" and not user["id_hash"]):
        if mode == "id":
            return "No student ID was found for this account. Check your ID. If it is correct, ask an administrator to register it."
        return "Access pending. Ask an administrator to approve your account before logging in."
    if mode == "none":
        if user["id_hash"]:
            return "This account requires a student ID. Choose I have an ID and enter it."
        return None
    if not user["id_hash"]:
        return "No student ID was found for this account. Check your ID or choose No ID to use your existing approval."
    try:
        value = accounts.student_id(request.form.get("student_id", ""))
    except accounts.InvalidAccount:
        return "Invalid student ID format. Check your ID and use 4 to 64 letters, digits, hyphens or underscores."
    if not accounts.matches_password(user["id_hash"], value):
        return "Incorrect student ID. Check the letters, numbers and capitalization, then try again."


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        notice = None
        if request.args.get("registered") == "pending":
            notice = "Account created. Waiting for admin approval. You can log in once an admin adds your student ID or approves access without one."
        if request.args.get("deleted") == "1":
            notice = "Account deleted."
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

    candidate = login_candidate(db(), email)
    encoded = candidate["password_hash"] if candidate else accounts.dummy_hash
    valid = accounts.matches_password(encoded, request.form.get("password", ""))
    if not valid or candidate is None or candidate["status"] != "ACTIVE":
        return render_template("auth.html", mode="login", values=request.form,
                               error="Invalid email or password."), 401

    portal = request.form.get("portal")
    mode = request.form.get("id_mode")
    if portal == "user" and mode == "none" and candidate["role"] == "USER" and not candidate["approved"]:
        with write_transaction() as connection:
            if login_candidate(connection, email) != candidate:
                abort(403)
            connection.execute(
                "INSERT INTO no_id_requests(user_id) VALUES (?) ON CONFLICT(user_id) DO NOTHING",
                (candidate["id"],),
            )
            declined = connection.execute(
                "SELECT declined_at FROM no_id_requests WHERE user_id = ?", (candidate["id"],),
            ).fetchone()[0]
        if declined:
            return render_template("auth.html", mode="login", values=request.form,
                                   error="Your No ID request was declined. Contact an administrator."), 401
        return render_template("auth.html", mode="login", values=request.form,
                               notice="Waiting for admin approval", waiting=True), 401
    error = access_error(candidate, portal, mode)
    if error:
        return render_template("auth.html", mode="login", values=request.form, error=error), 401

    with write_transaction() as connection:
        if login_candidate(connection, email) != candidate:
            abort(403)
        verified_id = request.form["student_id"].strip() if portal == "user" and mode == "id" else None
        if verified_id and accounts.id_taken(connection, email, verified_id):
            return render_template("auth.html", mode="login", values=request.form, error=accounts.ID_CONFLICT), 401
        # Consume the form session once. Concurrent requests cannot reuse it to log in.
        consumed = connection.execute(
            "DELETE FROM sessions WHERE token_hash = ? AND user_id IS NULL AND expires_at > ?",
            (g.session["token_hash"], int(time.time())),
        )
        if consumed.rowcount != 1:
            abort(403)
        if portal == "user":
            connection.execute(
                "INSERT INTO pending_tours(user_id) SELECT id FROM users WHERE id = ? AND last_login IS NULL",
                (candidate["id"],),
            )
        changed = connection.execute(
            """UPDATE users SET last_login = CURRENT_TIMESTAMP
               WHERE id = ? AND password_hash = ? AND status = 'ACTIVE'""",
            (candidate["id"], encoded),
        )
        if changed.rowcount != 1:
            abort(403)
        start_login(connection, candidate, portal, verified_id)
    return redirect(url_for("users.center" if portal == "admin" else "dashboard"), code=303)


@bp.post("/tour/dismiss")
@login_required
def dismiss_tour():
    with write_transaction() as connection:
        user = require_current_user(connection)
        connection.execute("DELETE FROM pending_tours WHERE user_id = ?", (user["id"],))
    return "", 204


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


def confirmed_password_hash():
    password = request.form.get("password", "")
    if password != request.form.get("confirmation"):
        raise accounts.InvalidAccount("Passwords did not match.")
    return accounts.password_hash(password)


@bp.route("/forgot-password/reset", methods=["GET", "POST"])
def reset_password():
    if not recovery.authorized(recovery.current()):
        return redirect(url_for("auth.forgot"), code=303)
    if request.method == "GET":
        return render_template("recovery.html", step=3)
    try:
        encoded = confirmed_password_hash()
    except accounts.InvalidAccount as error:
        return render_template("recovery.html", step=3, error=str(error)), 400
    if not recovery.reset(encoded):
        return redirect(url_for("auth.forgot"), code=303)
    return redirect(url_for("auth.login", reset=1), code=303)
