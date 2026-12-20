from flask import Blueprint, Response, abort, g, redirect, render_template, request, url_for

from . import community_bans
from .db import db, write_transaction
from .security import roles_required
from .social import MAX_ID, stream_video
from .users import admin_actor

bp = Blueprint("moderation", __name__, url_prefix="/admin/reports")
admin_required = roles_required("ADMIN", "SUPER_ADMIN")

# Hidden items have their own IDs so an old report cannot act on a later decision.
QUEUE = """SELECT id,publication,comment,reason,created_at FROM content_reports WHERE resolved_by IS NULL"""
HIDDEN = """SELECT id,publication,comment,reason,created_at FROM community_hidden"""


@bp.get("")
@admin_required
def index():
    hidden = request.args.get("tab") == "hidden"
    before = request.args.get("before", MAX_ID, type=int)
    if not 0 < before <= MAX_ID:
        abort(400)
    source = HIDDEN if hidden else QUEUE
    rows = db().execute(
        f"""SELECT r.*, p.body AS post_text, c.body AS comment_text, u.first_name, u.last_name, u.id AS author
            FROM ({source}) r JOIN publications p ON r.publication=p.id
            LEFT JOIN feed_comments c ON r.comment=c.id
            JOIN users u ON u.id=coalesce(c.author,p.author)
            WHERE p.section='community' AND r.id<? ORDER BY r.id DESC LIMIT 21""", (before,)
    ).fetchall()
    items = []
    for row in rows[:20]:
        files = db().execute(
            "SELECT name,mime FROM feed_files WHERE publication=? ORDER BY rowid", (row["publication"],)
        ).fetchall()
        status, stage = community_bans.next_action(db(), row)
        items.append(dict(row, files=files, ban_status=status, stage=stage))
    return render_template("reports.html", items=items, more=len(rows) > 20, hidden=hidden, view="reports",
                           durations=community_bans.DURATIONS)


@bp.post("/<int:item_id>/ban", defaults={"hidden": False})
@bp.post("/hidden/<int:item_id>/ban", defaults={"hidden": True})
@admin_required
def ban(item_id, hidden):
    if item_id > MAX_ID:
        abort(404)
    source = HIDDEN if hidden else QUEUE
    with write_transaction() as conn:
        actor = admin_actor(conn)
        item = conn.execute(
            f"""SELECT r.*, coalesce(c.author,p.author) AS author
                FROM ({source}) r JOIN publications p ON p.id=r.publication
                LEFT JOIN feed_comments c ON c.id=r.comment AND c.publication=p.id
                WHERE r.id=? AND p.section='community'""", (item_id,)
        ).fetchone()
        if not item:
            abort(409, "This item has already been reviewed or removed.")
        community_bans.issue(conn, item, actor, request.form.get("stage", type=int))
    return redirect(url_for("moderation.index", tab="hidden" if hidden else None, saved=1), code=303)


@bp.post("/permanent/<int:ban_id>")
@roles_required("SUPER_ADMIN")
def permanent(ban_id):
    action = request.form.get("action")
    if ban_id > MAX_ID or action not in ("approve", "decline"):
        abort(400)
    with write_transaction() as conn:
        actor = admin_actor(conn, super_only=True)
        community_bans.review(conn, ban_id, actor, action == "approve")
    return redirect(url_for("users.inbox", saved=1), code=303)


@bp.get("/media/<name>")
@admin_required
def media(name):
    row = db().execute(
        """SELECT f.mime, length(f.content) AS size FROM feed_files f JOIN publications p ON p.id=f.publication
           WHERE f.name=? AND p.section='community' AND (
             EXISTS(SELECT 1 FROM content_reports WHERE publication=p.id AND resolved_by IS NULL)
             OR EXISTS(SELECT 1 FROM community_hidden WHERE publication=p.id)
             OR (? AND EXISTS(SELECT 1 FROM community_bans WHERE publication=p.id AND state='pending')))""",
        (name, g.user["role"] == "SUPER_ADMIN"),
    ).fetchone()
    if not row:
        abort(404)
    if row["mime"] == "video/mp4":
        return stream_video(name, row["size"])
    if row["mime"] != "image/jpeg":
        abort(404)
    photo = db().execute("SELECT content FROM feed_files WHERE name=?", (name,)).fetchone()
    if not photo:
        abort(404)
    return Response(photo[0], mimetype="image/jpeg")


@bp.post("/<int:item_id>", defaults={"hidden": False})
@bp.post("/hidden/<int:item_id>", defaults={"hidden": True})
@admin_required
def decide(item_id, hidden=False):
    action = request.form.get("action")
    allowed = ("restore", "delete") if hidden else ("hide", "dismiss", "delete")
    if item_id > MAX_ID or action not in allowed:
        abort(400)
    source = HIDDEN if hidden else QUEUE
    with write_transaction() as conn:
        admin_actor(conn)
        row = conn.execute(
            f"""SELECT r.* FROM ({source}) r JOIN publications p ON p.id=r.publication
                WHERE r.id=? AND p.section='community'""", (item_id,)
        ).fetchone()
        if not row:
            abort(409, "This item has already been reviewed or removed.")
        post, comment = row["publication"], row["comment"]
        if action == "delete":
            if comment is None:
                conn.execute("DELETE FROM publications WHERE id=?", (post,))
            else:
                conn.execute("DELETE FROM feed_comments WHERE id=? AND publication=?", (comment, post))
        elif action == "restore":
            conn.execute("DELETE FROM community_hidden WHERE id=?", (item_id,))
        else:
            if action == "hide":
                conn.execute("INSERT INTO community_hidden(publication,comment,reason) VALUES (?,?,?)",
                             (post, comment, row["reason"]))
            # Close all reports for this exact target. Other comments are independent.
            conn.execute("DELETE FROM content_reports WHERE publication=? AND comment IS ? AND resolved_by IS NULL",
                         (post, comment))
    return redirect(url_for("moderation.index", tab="hidden" if hidden else None, saved=1), code=303)
