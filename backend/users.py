import sqlite3
import time
from uuid import uuid4

from flask import Blueprint, Response, abort, g, redirect, render_template, request, url_for

from . import accounts
from .db import db, write_transaction
from .images import prepare_image
from .security import (login_required, profile_encryption, profile_student_id, require_current_user, reserve_attempt,
                       revoke_user_sessions, roles_required, start_login)

bp = Blueprint("users", __name__)

UNREAD_REGISTRATIONS = """ FROM registrations r JOIN users u ON u.id = r.user_id
    WHERE u.role != 'SUPER_ADMIN' AND NOT EXISTS
    (SELECT 1 FROM registration_reads rr WHERE rr.user_id = r.user_id AND rr.admin_id = ?)"""

VISIBLE_STUDENT = """(? OR NOT EXISTS (
    SELECT 1 FROM users u WHERE u.email = student_directory.email AND u.role = 'SUPER_ADMIN'))"""


@bp.app_context_processor
def admin_badge():
    if not g.get("user") or g.user["portal"] != "admin":
        return {}
    if g.user["role"] == "SUPER_ADMIN":
        count = db().execute("SELECT COUNT(*) FROM deletion_requests WHERE state = 'pending'").fetchone()[0]
    else:
        count = db().execute(
            """SELECT COUNT(*) FROM deletion_requests d LEFT JOIN users t ON t.id=d.target_id
               WHERE d.requester_id=? AND d.decided_at IS NOT NULL AND d.read_at IS NULL
               AND (t.role IS NULL OR t.role != 'SUPER_ADMIN')""",
            (g.user["id"],),
        ).fetchone()[0]
    pending = db().execute("""SELECT COUNT(*) FROM no_id_requests r JOIN users u ON u.id=r.user_id
                              WHERE r.declined_at IS NULL AND u.role='USER'""").fetchone()[0]
    chat = db().execute(
        """SELECT COUNT(*) FROM admin_messages WHERE sender_id <> ?
           AND id > COALESCE((SELECT last_id FROM admin_chat_reads WHERE user_id = ?), 0)""",
        (g.user["id"], g.user["id"]),
    ).fetchone()[0]
    new_accounts = db().execute("SELECT COUNT(*)" + UNREAD_REGISTRATIONS, (g.user["id"],)).fetchone()[0]
    reports = db().execute(
        "SELECT COUNT(*) FROM community_review_items WHERE hidden=0 AND (NOT protected OR author=?)",
        (g.user["id"],),
    ).fetchone()[0]
    bans = 0
    if g.user["role"] == "SUPER_ADMIN":
        bans = db().execute("""SELECT COUNT(*) FROM community_bans b JOIN users u ON u.id=b.user_id
                               WHERE b.state='pending' AND u.role!='SUPER_ADMIN'""").fetchone()[0]
    return {"admin_unread": count + pending + new_accounts + reports + bans, "no_id_pending": pending,
            "reports": reports, "pending_bans": bans,
            "chat_unread": chat, "new_accounts": new_accounts}


@bp.get("/admin/notifications/count")
@roles_required("ADMIN", "SUPER_ADMIN")
def notification_count():
    return admin_badge()


def render_profile(error=None, status=200):
    owner = db().execute(
        """SELECT first_name, last_name, email, phone_number, masked_id
           FROM users LEFT JOIN login_access ON users.id = login_access.user_id
           WHERE users.id = ?""", (g.user["id"],),
    ).fetchone()
    return render_template("profile.html", values=owner, error=error, verified_id=profile_student_id(),
                           can_reveal=bool(owner["masked_id"] and profile_encryption())), status


@bp.get("/profile/photos/<token>")
@login_required
def photo(token):
    row = db().execute(
        """SELECT p.content FROM profile_photos p JOIN users u ON u.id=p.user_id
           WHERE p.token=? AND u.status='ACTIVE' AND (p.user_id=? OR ?='user')""",
        (token, g.user["id"], g.user["portal"]),
    ).fetchone()
    if not row:
        abort(404)
    return Response(row["content"], mimetype="image/jpeg")


@bp.post("/profile/photo")
@login_required
def upload_photo():
    image = prepare_image(request.files.get("photo"), avatar=True)
    if not image:
        return render_profile("Choose a photo first.", 400)
    with write_transaction() as conn:
        user = require_current_user(conn)
        conn.execute(
            """INSERT INTO profile_photos(user_id,token,content) VALUES (?,?,?)
               ON CONFLICT(user_id) DO UPDATE SET token=excluded.token, content=excluded.content""",
            (user["id"], uuid4().hex, image),
        )
    return redirect(url_for("users.profile", photo="saved"), code=303)


@bp.post("/profile/photo/remove")
@login_required
def remove_photo():
    with write_transaction() as conn:
        user = require_current_user(conn)
        conn.execute("DELETE FROM profile_photos WHERE user_id=?", (user["id"],))
    return redirect(url_for("users.profile", photo="removed"), code=303)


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
            if changing_email:
                if connection.execute("SELECT 1 FROM student_directory WHERE email = ?", (new_email,)).fetchone():
                    raise accounts.InvalidAccount("This email address is unavailable.")
                connection.execute("UPDATE student_directory SET email = ? WHERE email = ?", (new_email, user["email"]))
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


@bp.post("/profile/student-id")
@login_required
def link_student_id():
    value = request.form.get("student_id", "").strip()
    with write_transaction() as connection:
        user = require_current_user(connection)
        if connection.execute("SELECT 1 FROM login_access WHERE user_id = ? AND id_hash IS NOT NULL",
                              (user["id"],)).fetchone():
            abort(409)
        retry = reserve_attempt(connection, int(time.time()), [(f"link-id:{user['id']}", 8, 900)])
        entry = connection.execute("SELECT * FROM student_directory WHERE email = ?", (user["email"],)).fetchone()
        if (not retry and entry and accounts.names_match(entry, user["first_name"], user["last_name"])
                and accounts.matches_password(entry["id_hash"], value)):
            if accounts.id_taken(connection, user["email"], value):
                abort(409, accounts.ID_CONFLICT)
            save_access(connection, user["id"], (entry["id_hash"], entry["masked_id"]))
            start_login(connection, user, user["portal"], value)
            return redirect(url_for("users.profile", linked=1, _anchor="student-id"), code=303)
    if retry:
        return render_profile("Too many attempts. Try again later.", 429)
    return render_profile("Student ID not found for this profile. Check your ID or contact an administrator.", 400)


@bp.post("/profile/delete")
@login_required
def delete_self():
    if g.user["role"] == "SUPER_ADMIN" or request.form.get("confirm") != "delete":
        abort(403)
    try:
        verify_current_password()
    except accounts.InvalidAccount as error:
        return render_profile(str(error), 400)
    with write_transaction() as connection:
        user = require_current_user(connection)
        delete_account(connection, user, user)
    g.clear_session = True
    return redirect(url_for("auth.login", deleted=1), code=303)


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


def management_row(row, field="email"):
    """Redact before rendering, including attributes and confirmation dialogs."""
    address = row[field]
    if not address or address == g.user["email"]:
        return row
    local, _, domain = address.partition("@")
    suffix = domain.rpartition(".")[2] if "." in domain else "xxx"
    masked = f"{local[:1] if len(local) > 1 else ''}xxxxx@{domain[:1]}xxx.{suffix}"
    if masked == address:
        masked = "x" + masked
    return {**row, field: masked}


MANAGEMENT_QUERY = """SELECT users.id, first_name, last_name, email, role, status, users.created_at,
                       COALESCE((SELECT revision FROM account_revisions WHERE user_id=users.id),0) AS revision,
                       updated_at, last_login, a.masked_id, a.user_id AS approved,
                       nreq.id AS request_id, nreq.declined_at,
                       EXISTS(SELECT 1 FROM registration_cards rc WHERE rc.user_id = users.id) AS has_card,
                       EXISTS(SELECT 1 FROM no_id_approvers n WHERE n.user_id = users.id) AS can_approve
                       FROM users LEFT JOIN login_access a ON users.id = a.user_id
                       LEFT JOIN no_id_requests nreq ON users.id = nreq.user_id"""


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


PENDING_USER = "role = 'USER' AND status = 'ACTIVE' AND a.user_id IS NULL AND nreq.declined_at IS NULL"


@bp.get("/admin/registrations/<int:user_id>/card")
@roles_required("ADMIN", "SUPER_ADMIN")
def registration_card(user_id):
    if not 0 < user_id < 2**63:
        abort(404)
    card = db().execute(
        """SELECT rc.content FROM registration_cards rc JOIN users ON users.id=rc.user_id
           LEFT JOIN login_access a ON a.user_id=users.id
           LEFT JOIN no_id_requests nreq ON nreq.user_id=users.id
           WHERE users.id=? AND """ + PENDING_USER, (user_id,),
    ).fetchone()
    if not card:
        abort(404)
    return Response(card["content"], mimetype="image/jpeg", headers={"Cross-Origin-Resource-Policy": "same-origin"})


def directory(view):
    owner = g.user["role"] == "SUPER_ADMIN"
    after = request.args.get("after", 0, type=int)
    if not 0 <= after <= 2**63 - 1:
        abort(400)
    conditions = {"all": "", "admins": " AND role IN ('ADMIN','SUPER_ADMIN')",
                  "pending": " AND " + PENDING_USER}
    counts = db().execute(
        """SELECT COUNT(*) AS total, COUNT(*) FILTER (WHERE role <> 'USER') AS admins,
                  COUNT(*) FILTER (WHERE role = 'USER' AND status = 'ACTIVE' AND a.user_id IS NULL
                                   AND nreq.declined_at IS NULL) AS pending
           FROM users LEFT JOIN login_access a ON users.id = a.user_id
           LEFT JOIN no_id_requests nreq ON users.id = nreq.user_id
           WHERE ? OR users.role != 'SUPER_ADMIN'""", (owner,)
    ).fetchone()
    rows = db().execute(
        MANAGEMENT_QUERY + " WHERE users.id > ? AND (? OR users.role != 'SUPER_ADMIN')"
        + conditions[view] + " ORDER BY users.id LIMIT 51", (after, owner),
    ).fetchall()
    has_entries = db().execute("SELECT 1 FROM student_directory WHERE " + VISIBLE_STUDENT + " LIMIT 1",
                               (owner,)).fetchone() is not None
    return render_template("users.html", has_entries=has_entries, users=[management_row(row) for row in rows[:50]],
                           more=len(rows) > 50, counts=counts, view=view,
                           can_approve=can_approve_without_id(db(), g.user))


def managed_user(connection, user_id):
    if user_id > 2**63 - 1:
        abort(404)
    user = connection.execute(MANAGEMENT_QUERY + " WHERE users.id = ?", (user_id,)).fetchone()
    if user is None:
        abort(404)
    if user["role"] == "SUPER_ADMIN" and g.user["role"] != "SUPER_ADMIN":
        abort(403)
    return user


def admin_actor(connection, super_only=False):
    actor = require_current_user(connection)
    if actor["portal"] != "admin" or actor["role"] not in ("ADMIN", "SUPER_ADMIN"):
        abort(403)
    if super_only and actor["role"] != "SUPER_ADMIN":
        abort(403)
    return actor


def save_access(connection, user_id, credentials):
    connection.execute("DELETE FROM no_id_requests WHERE user_id = ?", (user_id,))
    connection.execute("UPDATE registrations SET submitted_hash = NULL, submitted_mask = NULL WHERE user_id = ?",
                       (user_id,))
    if credentials is None:
        connection.execute("DELETE FROM login_access WHERE user_id = ?", (user_id,))
    else:
        if credentials[0]:
            connection.execute("DELETE FROM student_directory WHERE email = (SELECT email FROM users WHERE id = ?)", (user_id,))
        connection.execute(
            """INSERT INTO login_access(user_id, id_hash, masked_id) VALUES (?, ?, ?)
               ON CONFLICT(user_id) DO UPDATE SET id_hash = excluded.id_hash, masked_id = excluded.masked_id""",
            (user_id, *credentials),
        )
    revoke_user_sessions(connection, user_id)


@bp.route("/admin/students", methods=["GET", "POST"])
@roles_required("ADMIN", "SUPER_ADMIN")
def students():
    if request.method == "GET":
        page = request.args.get("page", 1, type=int)
        if not 1 <= page <= 2**31:
            abort(400)
        rows = db().execute(
            "SELECT id, first_name, last_name, email, masked_id FROM student_directory WHERE "
            + VISIBLE_STUDENT + " ORDER BY id DESC LIMIT 51 OFFSET ?",
            (g.user["role"] == "SUPER_ADMIN", (page - 1) * 50),
        ).fetchall()
        return render_template("students.html", students=[management_row(row) for row in rows[:50]],
                               more=len(rows) > 50, page=page, view="all")
    try:
        if "user_id" not in request.form:
            first, last, email, _ = accounts.profile_fields(request.form)
        value = accounts.student_id(request.form.get("student_id", ""))
        credentials = accounts.protected_id(value)
    except accounts.InvalidAccount as error:
        abort(400, str(error))
    with write_transaction() as connection:
        actor = admin_actor(connection)
        if "user_id" in request.form:
            target = managed_user(connection, request.form.get("user_id", 0, type=int))
            if request.form.get("revision", type=int) != target["revision"]:
                abort(409, "Account changed. Review the account again.")
            first, last, email = target["first_name"], target["last_name"], target["email"]
        if accounts.id_taken(connection, email, value):
            abort(409, accounts.ID_CONFLICT)
        user = connection.execute(
            """SELECT u.id, u.first_name, u.last_name, u.role, u.status, a.user_id AS approved, a.id_hash
               FROM users u LEFT JOIN login_access a ON a.user_id = u.id WHERE u.email = ?""", (email,),
        ).fetchone()
        # This directory is now only for optional profile linking after No ID approval.
        if (not user or user["status"] != "ACTIVE" or user["id_hash"]
                or not accounts.names_match(user, first, last)
                or not ((user["role"] == "USER" and user["approved"])
                        or (user["role"] == "SUPER_ADMIN" and user["id"] == actor["id"]))):
            abort(409, "Select a registered account approved without an ID.")
        result = connection.execute(
            """INSERT INTO student_directory(first_name, last_name, email, id_hash, masked_id)
               VALUES (?, ?, ?, ?, ?) ON CONFLICT(email) DO NOTHING""",
            (first, last, email, *credentials),
        )
        if not result.rowcount:
            abort(409, "This email is already in the student directory.")
    return redirect(url_for("users.students", saved=1), code=303)


@bp.post("/admin/students/<int:entry_id>/remove")
@roles_required("ADMIN", "SUPER_ADMIN")
def remove_student_entry(entry_id):
    if entry_id >= 2**63:
        abort(404)
    with write_transaction() as connection:
        actor = admin_actor(connection)
        if not connection.execute("DELETE FROM student_directory WHERE id = ? AND " + VISIBLE_STUDENT,
                                  (entry_id, actor["role"] == "SUPER_ADMIN")).rowcount:
            abort(404)
    return redirect(url_for("users.students", saved=1), code=303)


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
        if accounts.id_taken(connection, email, request.form["student_id"]):
            abort(409, accounts.ID_CONFLICT)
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
        if mode == "id" and accounts.id_taken(connection, target["email"], request.form["student_id"]):
            abort(409, accounts.ID_CONFLICT)
        if request.form.get("source") == "pending" and (target["approved"] or target["status"] != "ACTIVE"):
            abort(409, "This request is no longer pending.")
        save_access(connection, user_id, credentials)
    endpoint = "users.center" if request.form.get("source") == "pending" else "users.index"
    return redirect(url_for(endpoint, saved=1), code=303)


@bp.route("/users/<int:user_id>", methods=["GET", "POST"])
@roles_required("SUPER_ADMIN", "ADMIN")
def detail(user_id):
    if request.method == "GET":
        return render_template("user.html", account=management_row(managed_user(db(), user_id)), statuses=accounts.STATUSES,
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


@bp.post("/admin/no-id/<int:item_id>")
@roles_required("ADMIN", "SUPER_ADMIN")
def decide_no_id(item_id):
    decision = request.form.get("decision")
    if item_id >= 2**63 or decision not in ("approve", "decline"):
        abort(400)
    with write_transaction() as connection:
        admin_actor(connection)
        item = connection.execute(
            """SELECT r.user_id FROM no_id_requests r JOIN users u ON u.id = r.user_id
               WHERE r.id = ? AND r.declined_at IS NULL AND u.role = 'USER' AND u.status = 'ACTIVE'
               AND NOT EXISTS (SELECT 1 FROM login_access WHERE user_id = r.user_id)""", (item_id,),
        ).fetchone()
        if item is None:
            abort(409, "This request is no longer pending.")
        if decision == "approve":
            save_access(connection, item["user_id"], (None, None))
        else:
            connection.execute("UPDATE no_id_requests SET declined_at = CURRENT_TIMESTAMP WHERE id = ?", (item_id,))
            connection.execute("DELETE FROM registration_cards WHERE user_id = ?", (item["user_id"],))
    endpoint = "users.inbox" if request.form.get("source") == "inbox" else "users.center"
    return redirect(url_for(endpoint, saved=decision), code=303)


@bp.get("/admin/notifications")
@roles_required("ADMIN", "SUPER_ADMIN")
def inbox():
    page = request.args.get("page", 1, type=int)
    if not 1 <= page <= 2**31:
        abort(400)
    owner = g.user["role"] == "SUPER_ADMIN"
    rows = db().execute(
        """SELECT d.*, r.first_name, r.last_name, t.email AS target_email
           FROM deletion_requests d JOIN users r ON r.id = d.requester_id
           LEFT JOIN users t ON t.id = d.target_id
           WHERE ? OR (d.requester_id = ? AND (t.role IS NULL OR t.role != 'SUPER_ADMIN'))
           ORDER BY CASE WHEN ? THEN d.state = 'pending' ELSE d.decided_at IS NOT NULL AND d.read_at IS NULL END DESC,
                    COALESCE(d.decided_at,d.created_at) DESC, d.id DESC LIMIT 26 OFFSET ?""",
        (owner, g.user["id"], owner, (page - 1) * 25),
    ).fetchall()
    requests = db().execute(
        """SELECT r.id AS request_id, r.created_at, u.first_name, u.last_name, u.email
           FROM no_id_requests r JOIN users u ON u.id = r.user_id
           WHERE r.declined_at IS NULL AND u.role='USER' ORDER BY r.id LIMIT 25 OFFSET ?""", ((page - 1) * 25,),
    ).fetchall()
    registrations = db().execute(
        """SELECT u.id, u.first_name, u.last_name, u.email, u.created_at, u.role, u.status,
                  EXISTS(SELECT 1 FROM login_access a WHERE a.user_id = u.id) AS approved"""
        + UNREAD_REGISTRATIONS + " ORDER BY u.id DESC LIMIT 25 OFFSET ?",
        (g.user["id"], (page - 1) * 25),
    ).fetchall()
    bans = db().execute(
        """SELECT b.*, u.first_name, u.last_name, a.first_name AS requester_first, a.last_name AS requester_last,
                  CASE WHEN b.comment IS NULL THEN p.body ELSE c.body END AS body
           FROM community_bans b JOIN users u ON u.id=b.user_id LEFT JOIN users a ON a.id=b.requested_by
           LEFT JOIN publications p ON p.id=b.publication LEFT JOIN feed_comments c ON c.id=b.comment
           WHERE b.state='pending' AND u.role!='SUPER_ADMIN' ORDER BY b.id LIMIT 25 OFFSET ?""", ((page - 1) * 25,),
    ).fetchall() if owner else []
    bans = [dict(ban, files=db().execute(
        "SELECT name,mime FROM feed_files WHERE publication=? ORDER BY rowid", (ban["publication"],)
    ).fetchall()) for ban in bans]
    return render_template("admin_inbox.html", items=[management_row(row, "target_email") for row in rows[:25]],
                           more=len(rows) > 25, page=page, bans=bans, owner=owner,
                           access_requests=[management_row(row) for row in requests],
                           registrations=[management_row(row) for row in registrations])


@bp.post("/admin/registrations/<int:user_id>/read")
@roles_required("ADMIN", "SUPER_ADMIN")
def read_registration(user_id):
    if user_id >= 2**63:
        abort(404)
    with write_transaction() as connection:
        actor = admin_actor(connection)
        connection.execute(
            """INSERT OR IGNORE INTO registration_reads(admin_id, user_id)
               SELECT ?, r.user_id FROM registrations r JOIN users u ON u.id=r.user_id
               WHERE r.user_id = ? AND u.role!='SUPER_ADMIN'""", (actor["id"], user_id),
        )
    return redirect(url_for("users.inbox"), code=303)


@bp.post("/admin/notifications/<int:item_id>/read")
@roles_required("ADMIN")
def read_decision(item_id):
    if item_id >= 2**63:
        abort(404)
    with write_transaction() as connection:
        actor = admin_actor(connection)
        changed = connection.execute(
            """UPDATE deletion_requests SET read_at = CURRENT_TIMESTAMP
               WHERE id = ? AND requester_id = ? AND decided_at IS NOT NULL""",
            (item_id, actor["id"]),
        )
        if not changed.rowcount:
            abort(404)
    return redirect(url_for("users.inbox"), code=303)


@bp.post("/users/<int:user_id>/request-deletion")
@roles_required("ADMIN")
def request_deletion(user_id):
    with write_transaction() as connection:
        actor = admin_actor(connection)
        target = managed_user(connection, user_id)
        if actor["role"] != "ADMIN" or target["role"] != "USER":
            abort(403)
        connection.execute(
            """INSERT INTO deletion_requests(requester_id,target_id,target_name) VALUES (?, ?, ?)
               ON CONFLICT(requester_id,target_id) WHERE state = 'pending' DO NOTHING""",
            (actor["id"], user_id, target["first_name"] + " " + target["last_name"]),
        )
    return redirect(url_for("users.inbox"), code=303)


def delete_account(connection, actor, target):
    if target["role"] == "SUPER_ADMIN" or (actor["id"] != target["id"] and actor["role"] != "SUPER_ADMIN"):
        abort(403)
    uid = target["id"]
    connection.execute("DELETE FROM student_directory WHERE email = ?", (target["email"],))
    connection.execute(
        """UPDATE deletion_requests SET state = 'deleted', decided_at = CURRENT_TIMESTAMP
           WHERE target_id = ? AND state = 'pending'""", (uid,),
    )
    connection.execute(
        """INSERT INTO deleted_user_high_water(singleton,last_id) VALUES (1,?)
           ON CONFLICT(singleton) DO UPDATE SET last_id = MAX(last_id,excluded.last_id)""", (uid,),
    )
    # Remove dependent records before SQLite cascades the account's private data.
    connection.execute("DELETE FROM proposals WHERE sender_id = ? OR recipient_id = ?", (uid, uid))
    connection.execute("DELETE FROM listings WHERE owner_id = ?", (uid,))
    connection.execute("DELETE FROM academic_resources WHERE owner_id = ?", (uid,))
    connection.execute("DELETE FROM notifications WHERE user_id = ?", (uid,))
    connection.execute("DELETE FROM feed_marks WHERE user_id = ?", (uid,))
    connection.execute("DELETE FROM feed_limits WHERE user_id = ?", (uid,))
    connection.execute("DELETE FROM moderation_blocks WHERE admin = ?", (uid,))
    connection.execute("DELETE FROM content_reports WHERE reporter = ?", (uid,))
    # Reopen reports without attributing another moderator's decisions to the owner.
    # The unique open-report index keeps one per reporter and item.
    connection.execute("UPDATE OR IGNORE content_reports SET resolved_by = NULL WHERE resolved_by = ?", (uid,))
    connection.execute("DELETE FROM content_reports WHERE resolved_by = ?", (uid,))
    connection.execute("UPDATE feed_comments SET parent = NULL WHERE parent IN (SELECT id FROM feed_comments WHERE author = ?)", (uid,))
    connection.execute("DELETE FROM feed_comments WHERE author = ?", (uid,))
    connection.execute("DELETE FROM publications WHERE author = ?", (uid,))
    connection.execute("DELETE FROM users WHERE id = ?", (uid,))


@bp.post("/users/<int:user_id>/delete")
@roles_required("SUPER_ADMIN")
def delete(user_id):
    with write_transaction() as connection:
        actor = admin_actor(connection, super_only=True)
        target = managed_user(connection, user_id)
        if target["role"] == "SUPER_ADMIN":
            abort(403)
        if request.form.get("revision", type=int) != target["revision"] or request.form.get("role") != target["role"]:
            abort(409, "Account changed. Review the account again.")
        delete_account(connection, actor, target)
    return redirect(url_for("users.index", deleted=1), code=303)


@bp.post("/admin/notifications/<int:item_id>/decision")
@roles_required("SUPER_ADMIN")
def decide_deletion(item_id):
    action = request.form.get("decision")
    if item_id >= 2**63 or action not in ("approve", "reject"):
        abort(400)
    with write_transaction() as connection:
        actor = admin_actor(connection, super_only=True)
        item = connection.execute(
            "SELECT target_id FROM deletion_requests WHERE id = ? AND state = 'pending'", (item_id,),
        ).fetchone()
        if not item or item["target_id"] is None:
            abort(409, "This request is no longer pending.")
        if action == "reject":
            connection.execute(
                "UPDATE deletion_requests SET state = 'rejected', decided_at = CURRENT_TIMESTAMP WHERE id = ?",
                (item_id,),
            )
        else:
            target = managed_user(connection, item["target_id"])
            if target["role"] != "USER":
                abort(409)
            delete_account(connection, actor, target)
    return redirect(url_for("users.inbox"), code=303)
