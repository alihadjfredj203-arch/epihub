from flask import Blueprint, abort, g, render_template, request

from .db import db, write_transaction
from .security import roles_required
from .users import admin_actor

bp = Blueprint("admin_chat", __name__, url_prefix="/admin/chat")
PAGE_SIZE = 40


@bp.get("")
@roles_required("ADMIN", "SUPER_ADMIN")
def index():
    return render_template("admin_chat.html", view="chat")


@bp.get("/messages")
@roles_required("ADMIN", "SUPER_ADMIN")
def messages():
    newer = "after" in request.args
    if newer and "before" in request.args:
        abort(400)
    cursor = request.args.get("after" if newer else "before", "0" if newer else str(2**63 - 1))
    if not cursor.isascii() or not cursor.isdigit() or len(cursor) > 19 or int(cursor) >= 2**63:
        abort(400)
    direction = "m.id > ? ORDER BY m.id ASC" if newer else "m.id < ? ORDER BY m.id DESC"
    revision = db().execute("SELECT COALESCE(MAX(revision), 0) FROM admin_chat_deletions").fetchone()[0]
    since = request.args.get("revision", revision, type=int)
    if not 0 <= since <= revision:
        abort(400)
    deleted = db().execute(
        "SELECT message_id FROM admin_chat_deletions WHERE revision > ? AND revision <= ?", (since, revision),
    ).fetchall()
    rows = db().execute(
        """SELECT m.id, m.body, m.created_at, u.first_name, u.last_name, m.sender_id = ? AS mine
           FROM admin_messages m JOIN users u ON u.id = m.sender_id WHERE """ + direction + " LIMIT ?",
        (g.user["id"], int(cursor), PAGE_SIZE + 1),
    ).fetchall()
    items = [dict(row) for row in rows[:PAGE_SIZE]]
    if not newer:
        items.reverse()
    return {"messages": items, "more": len(rows) > PAGE_SIZE,
            "revision": revision, "deleted": [row[0] for row in deleted]}


@bp.post("/messages/<int:message_id>/delete")
@roles_required("ADMIN", "SUPER_ADMIN")
def delete(message_id):
    if message_id >= 2**63:
        abort(404)
    with write_transaction() as connection:
        actor = admin_actor(connection)
        result = connection.execute(
            "DELETE FROM admin_messages WHERE id = ? AND sender_id = ?", (message_id, actor["id"]),
        )
        if not result.rowcount:
            abort(404)
    return "", 204


@bp.post("/messages")
@roles_required("ADMIN", "SUPER_ADMIN")
def send():
    body = request.form.get("body", "").strip()
    if not 1 <= len(body) <= 2000 or "\x00" in body:
        abort(400)
    with write_transaction() as connection:
        actor = admin_actor(connection)
        connection.execute("INSERT INTO admin_messages(sender_id, body) VALUES (?, ?)", (actor["id"], body))
    return "", 204


@bp.post("/read")
@roles_required("ADMIN", "SUPER_ADMIN")
def read():
    last = request.form.get("last", type=int)
    if last is None or not 0 < last < 2**63:
        abort(400)
    with write_transaction() as connection:
        actor = admin_actor(connection)
        connection.execute(
            """INSERT INTO admin_chat_reads(user_id,last_id)
               SELECT ?, id FROM admin_messages WHERE id = ?
               ON CONFLICT(user_id) DO UPDATE SET last_id = MAX(last_id, excluded.last_id)""",
            (actor["id"], last),
        )
    return "", 204
