import sqlite3

from flask import Blueprint, abort, g, redirect, render_template, request, url_for

from . import accounts
from .db import db, write_transaction
from .security import login_required, require_current_user, revoke_user_sessions, roles_required

bp = Blueprint("users", __name__)
PROFILE_COLUMNS = "id, first_name, last_name, email, role, status, created_at, updated_at, last_login"


def render_profile(error=None, status=200):
    owner = db().execute(
        "SELECT first_name, last_name, email, phone_number FROM users WHERE id = ?", (g.user["id"],),
    ).fetchone()
    return render_template("profile.html", values=owner, error=error), status


def verify_current_password():
    encoded = db().execute(
        "SELECT password_hash FROM users WHERE id = ?", (g.user["id"],),
    ).fetchone()["password_hash"]
    if not accounts.matches_password(encoded, request.form.get("current_password", "")):
        raise accounts.InvalidAccount("Your current password is incorrect.")
    return encoded


@bp.route("/profile", methods=["GET", "POST"])
@login_required
def profile():
    if request.method == "GET":
        return render_profile()

    try:
        fields = accounts.profile_fields(request.form)
        new_email = fields[2]
        changing_email = g.user["email"] != new_email
        if changing_email:
            verify_current_password()
        with write_transaction() as connection:
            user = require_current_user(connection)
            # A changed or removed contact must disappear from previous exchanges.
            contacts = {"id": user["id"], "email": new_email, "phone": fields[3]}
            connection.execute(
                """UPDATE proposals SET sender_contact = NULL
                   WHERE sender_id = :id AND sender_contact IS NOT :email AND sender_contact IS NOT :phone""",
                contacts,
            )
            connection.execute(
                """UPDATE proposals SET recipient_contact = NULL
                   WHERE recipient_id = :id AND recipient_contact IS NOT :email AND recipient_contact IS NOT :phone""",
                contacts,
            )
            connection.execute(
                """UPDATE users SET first_name = ?, last_name = ?, email = ?, phone_number = ?,
                   updated_at = CURRENT_TIMESTAMP WHERE id = ?""",
                (*fields, user["id"]),
            )
            if changing_email:
                revoke_user_sessions(connection, user["id"])
    except accounts.InvalidAccount as error:
        return render_profile(str(error), 400)
    except sqlite3.IntegrityError as error:
        if not accounts.is_duplicate_email(error):
            raise
        return render_profile("An account already uses this email address.", 409)
    if changing_email:
        return redirect(url_for("auth.login"), code=303)
    return redirect(url_for("users.profile", saved=1), code=303)


@bp.post("/profile/password")
@login_required
def change_password():
    try:
        verify_current_password()
        encoded = accounts.password_hash(request.form.get("password", ""))
    except accounts.InvalidAccount as error:
        return render_profile(str(error), 400)

    with write_transaction() as connection:
        user = require_current_user(connection)
        connection.execute(
            "UPDATE users SET password_hash = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (encoded, user["id"]),
        )
        revoke_user_sessions(connection, user["id"])
    return redirect(url_for("auth.login"), code=303)


@bp.get("/users")
@roles_required("SUPER_ADMIN")
def index():
    after = request.args.get("after", 0, type=int)
    if not 0 <= after <= 2**63 - 1:
        abort(400)
    rows = db().execute(
        f"SELECT {PROFILE_COLUMNS} FROM users WHERE id > ? ORDER BY id LIMIT 51", (after,),
    ).fetchall()
    return render_template("users.html", users=rows[:50], more=len(rows) > 50)


def managed_user(connection, user_id):
    if user_id > 2**63 - 1:
        abort(404)
    user = connection.execute(
        f"SELECT {PROFILE_COLUMNS} FROM users WHERE id = ?", (user_id,),
    ).fetchone()
    if user is None:
        abort(404)
    return user


@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@roles_required("SUPER_ADMIN")
def detail(user_id):
    if request.method == "GET":
        return render_template("user.html", account=managed_user(db(), user_id),
                               roles=accounts.ROLES, statuses=accounts.STATUSES)

    role = request.form.get("role")
    status = request.form.get("status")
    if role not in accounts.ROLES or status not in accounts.STATUSES:
        abort(400, "Select a valid role and status.")
    with write_transaction() as connection:
        actor = require_current_user(connection, "SUPER_ADMIN")
        target = managed_user(connection, user_id)
        if (role, status) != (target["role"], target["status"]):
            if (target["role"], target["status"]) == ("SUPER_ADMIN", "ACTIVE"):
                other = connection.execute(
                    "SELECT 1 FROM users WHERE role = 'SUPER_ADMIN' AND status = 'ACTIVE' AND id <> ?",
                    (user_id,),
                ).fetchone()
                if other is None and (role, status) != ("SUPER_ADMIN", "ACTIVE"):
                    abort(409, "EPIHUB must have at least one active super administrator.")
            connection.execute(
                "UPDATE users SET role = ?, status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (role, status, user_id),
            )
            revoke_user_sessions(connection, user_id)
    endpoint = "auth.login" if actor["id"] == user_id and g.get("clear_session") else "users.index"
    return redirect(url_for(endpoint), code=303)
