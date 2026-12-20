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
        return render_profile("This email address is unavailable.", 409)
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


MANAGEMENT_QUERY = f"""SELECT {PROFILE_COLUMNS}, a.masked_id, a.user_id AS approved,
                       EXISTS(SELECT 1 FROM no_id_approvers n WHERE n.user_id = users.id) AS can_approve
                       FROM users LEFT JOIN login_access a ON users.id = a.user_id"""


def can_approve_without_id(connection, actor):
    return actor["role"] == "SUPER_ADMIN" or connection.execute(
        "SELECT 1 FROM no_id_approvers WHERE user_id = ?", (actor["id"],),
    ).fetchone() is not None


@bp.get("/admin")
@roles_required("SUPER_ADMIN", "ADMIN")
def center():
    return directory("pending")


@bp.get("/users")
@roles_required("SUPER_ADMIN", "ADMIN")
def index():
    return directory("admins" if request.args.get("view") == "admins" else "all")


def directory(view):
    after = request.args.get("after", 0, type=int)
    if not 0 <= after <= 2**63 - 1:
        abort(400)
    conditions = {"all": "", "admins": " AND role IN ('ADMIN','SUPER_ADMIN')",
                  "pending": " AND role = 'USER' AND status = 'ACTIVE' AND a.user_id IS NULL"}
    counts = db().execute(
        """SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE role <> 'USER') AS admins,
                  COUNT(*) FILTER (WHERE role = 'USER' AND status = 'ACTIVE' AND a.user_id IS NULL) AS pending
           FROM users LEFT JOIN login_access a ON users.id = a.user_id"""
    ).fetchone()
    rows = db().execute(
        MANAGEMENT_QUERY + " WHERE id > ?" + conditions[view] + " ORDER BY id LIMIT 51", (after,),
    ).fetchall()
    return render_template("users.html", users=rows[:50], more=len(rows) > 50, counts=counts, view=view,
                           can_approve=can_approve_without_id(db(), g.user))


def managed_user(connection, user_id):
    if user_id > 2**63 - 1:
        abort(404)
    user = connection.execute(MANAGEMENT_QUERY + " WHERE id = ?", (user_id,)).fetchone()
    if user is None:
        abort(404)
    return user


def admin_actor(connection, super_only=False):
    actor = require_current_user(connection)
    if actor["portal"] != "admin" or actor["role"] not in ("ADMIN", "SUPER_ADMIN"):
        abort(403)
    if super_only and actor["role"] != "SUPER_ADMIN":
        abort(403)
    return actor


def save_access(connection, user_id, credentials):
    if credentials is None:
        connection.execute("DELETE FROM login_access WHERE user_id = ?", (user_id,))
    else:
        connection.execute(
            """INSERT INTO login_access(user_id, id_hash, masked_id) VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET id_hash = excluded.id_hash, masked_id = excluded.masked_id""",
            (user_id, *credentials),
        )
    revoke_user_sessions(connection, user_id)


@bp.post("/users/admins")
@roles_required("SUPER_ADMIN")
def appoint():
    try:
        email = accounts.email_address(request.form.get("email", ""))
        credentials = accounts.protected_id(request.form.get("student_id", ""))
    except accounts.InvalidAccount as error:
        abort(400, str(error))
    name = " ".join(request.form.get("name", "").casefold().split())
    with write_transaction() as connection:
        admin_actor(connection, super_only=True)
        target = connection.execute(
            "SELECT id, first_name, last_name, role, status FROM users WHERE email = ?", (email,),
        ).fetchone()
        if not target or name != " ".join((target["first_name"] + " " + target["last_name"]).casefold().split()):
            abort(400, "Enter the full name and email of a registered account.")
        if target["role"] == "SUPER_ADMIN" or target["status"] != "ACTIVE":
            abort(409, "Choose an active account other than the Super Admin.")
        connection.execute("UPDATE users SET role = 'ADMIN', updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                           (target["id"],))
        save_access(connection, target["id"], credentials)
    return redirect(url_for("users.index", view="admins", saved=1), code=303)


@bp.post("/users/<int:user_id>/no-id-permission")
@roles_required("SUPER_ADMIN")
def no_id_permission(user_id):
    allow = request.form.get("allow")
    if allow not in ("0", "1"):
        abort(400)
    with write_transaction() as connection:
        admin_actor(connection, super_only=True)
        if managed_user(connection, user_id)["role"] != "ADMIN":
            abort(403)
        if allow == "1":
            connection.execute("INSERT OR IGNORE INTO no_id_approvers(user_id) VALUES (?)", (user_id,))
        else:
            connection.execute("DELETE FROM no_id_approvers WHERE user_id = ?", (user_id,))
    return redirect(url_for("users.index", view="admins", saved=1), code=303)


@bp.post("/users/<int:user_id>/access")
@roles_required("SUPER_ADMIN", "ADMIN")
def access(user_id):
    mode = request.form.get("id_mode")
    if mode not in ("id", "none", "pending"):
        abort(400)
    credentials = None if mode == "pending" else (None, None)
    if mode == "id":
        try:
            credentials = accounts.protected_id(request.form.get("student_id", ""))
        except accounts.InvalidAccount as error:
            abort(400, str(error))
    with write_transaction() as connection:
        actor = admin_actor(connection)
        if mode == "none" and not can_approve_without_id(connection, actor):
            abort(403)
        target = managed_user(connection, user_id)
        if target["role"] != "USER":
            abort(403)
        save_access(connection, user_id, credentials)
    endpoint = "users.center" if request.form.get("source") == "pending" else "users.index"
    return redirect(url_for(endpoint, saved=1), code=303)


@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@roles_required("SUPER_ADMIN", "ADMIN")
def detail(user_id):
    if request.method == "GET":
        return render_template("user.html", account=managed_user(db(), user_id), statuses=accounts.STATUSES,
                               can_approve=can_approve_without_id(db(), g.user))

    role = request.form.get("role")
    status = request.form.get("status")
    if role not in accounts.ROLES or status not in accounts.STATUSES:
        abort(400, "Select a valid role and status.")
    with write_transaction() as connection:
        admin_actor(connection, super_only=True)
        target = managed_user(connection, user_id)
        if target["role"] == "SUPER_ADMIN":
            abort(409, "The Super Admin account is protected.")
        if role != target["role"] and role != "USER":
            abort(403)
        if (role, status) != (target["role"], target["status"]):
            if role != "ADMIN":
                connection.execute("DELETE FROM no_id_approvers WHERE user_id = ?", (user_id,))
            connection.execute(
                "UPDATE users SET role = ?, status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                (role, status, user_id),
            )
            revoke_user_sessions(connection, user_id)
    return redirect(url_for("users.index", saved=1), code=303)
