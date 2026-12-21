from uuid import uuid4

from flask import Blueprint, Response, abort, g, redirect, render_template, request, url_for
from werkzeug.exceptions import RequestedRangeNotSatisfiable

from . import community_bans
from .db import db, write_transaction
from .images import prepare_image
from .notifications import notify
from .security import login_required, require_current_user

bp = Blueprint("social", __name__, url_prefix="/community")
REACTIONS = {"like": "👍", "love": "❤️", "care": "🤗", "haha": "😂", "wow": "😮", "sad": "😢", "angry": "😡"}
POSTS = """SELECT p.id, p.author, p.body, p.created_at, u.first_name, u.last_name, u.role!='SUPER_ADMIN' AS reportable,
           (SELECT token FROM profile_photos WHERE user_id=u.id) AS photo_token,
           (SELECT count(*) FROM community_comments c JOIN users a ON a.id=c.author
            WHERE c.publication=p.id AND a.status='ACTIVE') AS total
           FROM community_posts p JOIN users u ON u.id=p.author
           WHERE p.section='community' AND u.status='ACTIVE'"""
MAX_ID = 2**63 - 1
VIDEO_MB = 25


def community_actor(conn):
    actor = require_current_user(conn)
    if community_bans.active(conn, actor["id"]):
        abort(403, "Community ban in effect")
    return actor


@bp.before_request
def community_access():
    if not g.user:
        return
    ban = community_bans.active(db(), g.user["id"])
    if ban:
        return render_template("community_banned.html", ban=ban,
                               duration=community_bans.DURATIONS[ban["stage"] - 1]), 403
    if request.endpoint == "social.rules":
        return
    if not db().execute("SELECT 1 FROM community_acceptances WHERE user_id=?", (g.user["id"],)).fetchone():
        if request.endpoint == "social.feed":
            return redirect(url_for("social.rules", post_id=request.view_args.get("post_id")))
        abort(403, "Accept the Community rules first.")


@bp.route("/rules", methods=["GET", "POST"])
@login_required
def rules():
    post_id = request.args.get("post_id", type=int)
    if request.method == "POST":
        if request.form.get("accept") != "yes":
            abort(400, "Accept the Community rules first.")
        with write_transaction() as conn:
            actor = community_actor(conn)
            conn.execute("INSERT OR IGNORE INTO community_acceptances(user_id) VALUES (?)", (actor["id"],))
        return redirect(url_for("social.feed", post_id=post_id), code=303)
    accepted = db().execute("SELECT 1 FROM community_acceptances WHERE user_id=?", (g.user["id"],)).fetchone()
    return render_template("community_rules.html", accepted=accepted)


@bp.post("/<int:post_id>/report")
@bp.post("/<int:post_id>/comments/<int:comment_id>/report")
@login_required
def report(post_id, comment_id=None):
    reason = request.form.get("reason", "").strip()
    if not 1 <= len(reason) <= 500:
        abort(400, "Describe the problem in 1 to 500 characters.")
    with write_transaction() as conn:
        user = community_actor(conn)
        target = post_by_id(post_id)
        if comment_id is not None:
            if comment_id > MAX_ID:
                abort(404)
            target = conn.execute(
                """SELECT u.role!='SUPER_ADMIN' AS reportable FROM community_comments c
                   JOIN users u ON u.id=c.author WHERE c.id=? AND c.publication=?""", (comment_id, post_id)
            ).fetchone()
            if not target:
                abort(404)
        if not target["reportable"]:
            abort(403)
        saved = conn.execute(
            """INSERT INTO content_reports(reporter,publication,comment,reason)
               VALUES (?,?,?,?) ON CONFLICT DO NOTHING""", (user["id"], post_id, comment_id, reason)
        ).rowcount
    return redirect(url_for("social.feed", post_id=post_id, reported="sent" if saved else "pending"), code=303)


def post_by_id(post_id):
    if not 0 < post_id <= MAX_ID:
        abort(404)
    row = db().execute(POSTS + " AND p.id=?", (post_id,)).fetchone()
    if not row:
        abort(404)
    return row


def decorate(row, limit, before=MAX_ID):
    post = dict(row)
    media = db().execute(
        "SELECT name,mime FROM feed_files WHERE publication=? ORDER BY rowid", (row["id"],)
    ).fetchall()
    post["photos"] = [f for f in media if f["mime"] == "image/jpeg"]
    post["video"] = next((f["name"] for f in media if f["mime"] == "video/mp4"), None)
    counts = db().execute(
        """SELECT reaction, count(*) AS votes, max(user_id=?) AS mine FROM feed_reactions
           WHERE publication=? GROUP BY reaction""", (g.user["id"], row["id"])
    ).fetchall()
    post["votes"] = {r["reaction"]: r["votes"] for r in counts}
    post["mine"] = next((r["reaction"] for r in counts if r["mine"]), None)
    comments = db().execute(
        """SELECT c.id, c.author, c.body, c.created_at, u.first_name, u.last_name, u.role!='SUPER_ADMIN' AS reportable,
                  (SELECT token FROM profile_photos WHERE user_id=u.id) AS photo_token
           FROM community_comments c JOIN users u ON u.id=c.author
           WHERE c.publication=? AND c.id<? AND u.status='ACTIVE'
           ORDER BY c.id DESC LIMIT ?""", (row["id"], before, limit + 1)
    ).fetchall()
    post["comments"] = comments[:limit][::-1]
    post["more"] = len(comments) > limit
    return post


@bp.get("")
@bp.get("/<int:post_id>")
@login_required
def feed(post_id=None):
    before = request.args.get("before", MAX_ID, type=int)
    if not 0 < before <= MAX_ID:
        abort(400)
    if post_id is not None:
        posts = [decorate(post_by_id(post_id), 30, before)]
        more = False
    else:
        rows = db().execute(POSTS + " AND p.id<? ORDER BY p.id DESC LIMIT 11", (before,)).fetchall()
        posts = [decorate(row, 2) for row in rows[:10]]
        more = len(rows) > 10
    return render_template("community.html", posts=posts, thread=post_id, more=more,
                           older=before != MAX_ID, reactions=REACTIONS, video_mb=VIDEO_MB)


@bp.get("/photos/<name>")
@login_required
def photo(name):
    row = db().execute(
        """SELECT f.content FROM feed_files f JOIN community_posts p ON p.id=f.publication
           JOIN users u ON u.id=p.author WHERE f.name=? AND f.mime='image/jpeg'
           AND p.section='community' AND u.status='ACTIVE'""", (name,)
    ).fetchone()
    if not row:
        abort(404)
    return Response(row["content"], mimetype="image/jpeg")


def mp4_boxes(data):
    # Walk only direct children, skipping media payloads without copying them.
    while len(data) >= 8:
        size = int.from_bytes(data[:4], "big") or len(data)
        header = 8
        if size == 1:
            size = int.from_bytes(data[8:16], "big")
            header = 16
        if not header <= size <= len(data):
            abort(400, "Choose a valid MP4 video.")
        yield bytes(data[4:8]), data[header:size]
        data = data[size:]
    if data:
        abort(400, "Choose a valid MP4 video.")


def read_video(upload):
    limit = VIDEO_MB * 1024 * 1024
    data = upload.read(limit + 1)
    if len(data) > limit:
        abort(400, "Video exceeds the size limit.")
    if not upload.filename.lower().endswith(".mp4") or data[4:8] != b"ftyp":
        abort(400, "Choose a valid MP4 video.")
    has_media = has_video = False
    for kind, box in mp4_boxes(memoryview(data)):
        if kind == b"mdat" and box:
            has_media = True
        if kind == b"moov":
            # A video handler distinguishes a movie from an audio-only MP4.
            has_video = any(
                handler[8:12] == b"vide"
                for tag, track in mp4_boxes(box) if tag == b"trak"
                for tag, media in mp4_boxes(track) if tag == b"mdia"
                for tag, handler in mp4_boxes(media) if tag == b"hdlr"
            )
    if not (has_video and has_media):
        abort(400, "Choose a valid MP4 video.")
    return data


@bp.get("/videos/<name>")
@login_required
def video(name):
    row = db().execute(
        """SELECT length(f.content) AS size FROM feed_files f JOIN community_posts p ON p.id=f.publication
           JOIN users u ON u.id=p.author WHERE f.name=? AND f.mime='video/mp4'
           AND p.section='community' AND u.status='ACTIVE'""", (name,)
    ).fetchone()
    if not row:
        abort(404)
    return stream_video(name, row["size"])


def stream_video(name, size):
    start, stop = 0, size
    headers = {"Accept-Ranges": "bytes"}
    if "Range" in request.headers:
        bounds = request.range.range_for_length(size) if request.range else None
        if not bounds:
            raise RequestedRangeNotSatisfiable(size)
        start, stop = bounds
        headers["Content-Range"] = f"bytes {start}-{stop-1}/{size}"
    content = b""
    if request.method != "HEAD":
        chunk = db().execute("SELECT substr(content,?,?) FROM feed_files WHERE name=?",
                             (start + 1, stop - start, name)).fetchone()
        if not chunk:
            abort(404)
        content = chunk[0]
    response = Response(content, status=206 if "Content-Range" in headers else 200,
                        headers=headers, mimetype="video/mp4")
    response.content_length = stop - start
    return response


@bp.post("/publish")
@login_required
def compose():
    body = request.form.get("body", "").strip()
    uploads = [f for f in request.files.getlist("photos") if f.filename]
    videos = [f for f in request.files.getlist("video") if f.filename]
    if not body and not uploads and not videos:
        abort(400, "Write a post or add a photo or video.")
    if len(videos) > 1:
        abort(400, "Choose one video per post.")
    if len(body) > 5000 or len(uploads) > 3:
        abort(400, "Use up to 5,000 characters and 3 photos.")
    images = [prepare_image(upload) for upload in uploads]
    clip = read_video(videos[0]) if videos else None
    with write_transaction() as conn:
        user = community_actor(conn)
        conn.execute("INSERT OR IGNORE INTO feed_categories(section,name) VALUES ('community','General')")
        post_id = conn.execute(
            """INSERT INTO publications(section,category_id,author,title,body)
               SELECT section,id,?,'',? FROM feed_categories WHERE section='community' AND name='General'""",
            (user["id"], body),
        ).lastrowid
        conn.executemany(
            "INSERT INTO feed_files(name,publication,mime,content) VALUES (?,?,'image/jpeg',?)",
            [(uuid4().hex, post_id, image) for image in images],
        )
        if clip:
            conn.execute("INSERT INTO feed_files(name,publication,mime,content) VALUES (?,?,'video/mp4',?)",
                         (uuid4().hex, post_id, clip))
    return redirect(url_for("social.feed", _anchor=f"post-{post_id}"), code=303)


def alert_author(conn, post, message):
    if post["author"] == g.user["id"]:
        return
    unread = conn.execute(
        """SELECT 1 FROM feed_activity a JOIN notifications n ON n.id=a.notification
           WHERE a.publication=? AND n.user_id=? AND n.message=? AND n.read_at IS NULL LIMIT 1""",
        (post["id"], post["author"], message),
    ).fetchone()
    if not unread:
        notification = notify(conn, post["author"], "CAMPUS", message)
        conn.execute("INSERT INTO feed_activity(notification,publication) VALUES (?,?)",
                     (notification, post["id"]))


@bp.post("/<int:post_id>/react")
@login_required
def react(post_id):
    kind = request.form.get("reaction")
    if kind not in REACTIONS:
        abort(400)
    with write_transaction() as conn:
        user = community_actor(conn)
        post = post_by_id(post_id)
        key = (post_id, user["id"])
        old = conn.execute("SELECT reaction FROM feed_reactions WHERE publication=? AND user_id=?", key).fetchone()
        if old and old["reaction"] == kind:
            conn.execute("DELETE FROM feed_reactions WHERE publication=? AND user_id=?", key)
        else:
            conn.execute(
                """INSERT INTO feed_reactions(publication,user_id,reaction) VALUES (?,?,?)
                   ON CONFLICT(publication,user_id) DO UPDATE SET reaction=excluded.reaction""", (*key, kind))
            if not old:
                alert_author(conn, post, "Someone reacted to your community post.")
    return redirect(url_for("social.feed", post_id=post_id, _anchor="responses"), code=303)


@bp.post("/<int:post_id>/comment")
@login_required
def comment(post_id):
    body = request.form.get("body", "").strip()
    if not 1 <= len(body) <= 1000:
        abort(400, "Enter a comment of 1 to 1,000 characters.")
    with write_transaction() as conn:
        user = community_actor(conn)
        post = post_by_id(post_id)
        conn.execute("INSERT INTO feed_comments(publication,author,body) VALUES (?,?,?)",
                     (post_id, user["id"], body))
        alert_author(conn, post, "Someone commented on your community post.")
    return redirect(url_for("social.feed", post_id=post_id, _anchor="responses"), code=303)


@bp.post("/<int:post_id>/delete")
@bp.post("/<int:post_id>/comments/<int:comment_id>/delete")
@login_required
def delete(post_id, comment_id=None):
    with write_transaction() as conn:
        user = community_actor(conn)
        post = post_by_id(post_id)
        if comment_id is None:
            if post["author"] != user["id"]:
                abort(403)
            conn.execute("DELETE FROM publications WHERE id=?", (post_id,))
        elif comment_id > MAX_ID or not conn.execute(
            "DELETE FROM feed_comments WHERE id=? AND publication=? AND author=?",
            (comment_id, post_id, user["id"]),
        ).rowcount:
            abort(404)
    return redirect(url_for("social.feed", post_id=post_id if comment_id else None), code=303)
