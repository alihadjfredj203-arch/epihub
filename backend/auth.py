import sqlite3
import time

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from . import accounts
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


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("dashboard"))
    if request.method == "GET":
        notice = "Account created. You can now log in." if request.args.get("registered") else None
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
