from io import BytesIO

from flask import Blueprint, abort, g, redirect, request, send_file, url_for

from .db import db, write_transaction
from .notifications import notify
from .security import login_required, require_current_user

bp = Blueprint("resources", __name__)
KINDS = ("Course", "Tutorial", "Exam", "Correction")


def for_user(user_id):
    return db().execute(
        "SELECT id, title, subject, kind, created_at FROM academic_resources "
        "WHERE owner_id = ? ORDER BY id DESC", (user_id,),
    ).fetchall()


@bp.post("/resources")
@login_required
def upload():
    title = request.form.get("title", "").strip()
    subject = request.form.get("subject", "").strip()
    kind = request.form.get("kind")
    file = request.files.get("file")
    if not 1 <= len(title) <= 100 or not 1 <= len(subject) <= 80 or kind not in KINDS or file is None:
        abort(400, "Enter a title and subject, select a category, and choose a PDF.")
    content = file.read(8 * 1024 * 1024 + 1)
    if len(content) > 8 * 1024 * 1024 or not content.startswith(b"%PDF-") or b"%%EOF" not in content[-1024:]:
        abort(400, "Choose a valid PDF no larger than 8 MB.")
    with write_transaction() as connection:
        user = require_current_user(connection)
        count, total = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(length(content)), 0) FROM academic_resources WHERE owner_id = ?",
            (user["id"],),
        ).fetchone()
        if count >= 100 or total + len(content) > 64 * 1024 * 1024:
            abort(409, "Your library is full. Remove a document before uploading another.")
        connection.execute(
            "INSERT INTO academic_resources (owner_id, title, subject, kind, content) VALUES (?, ?, ?, ?, ?)",
            (user["id"], title, subject, kind, content),
        )
        notify(connection, user["id"], "ACADEMIC", f"Added to your academic library: {title}.")
    return redirect(url_for("dashboard", resource="added", _anchor="library"), code=303)


@bp.get("/resources/<int:resource_id>")
@login_required
def download(resource_id):
    row = None
    if resource_id < 2**63:
        row = db().execute(
            "SELECT content FROM academic_resources WHERE id = ? AND owner_id = ?",
            (resource_id, g.user["id"]),
        ).fetchone()
    if row is None:
        abort(404)
    return send_file(BytesIO(row["content"]), mimetype="application/pdf", as_attachment=True,
                     download_name=f"epihub-resource-{resource_id}.pdf")


@bp.post("/resources/<int:resource_id>/delete")
@login_required
def delete(resource_id):
    if resource_id >= 2**63:
        abort(404)
    with write_transaction() as connection:
        user = require_current_user(connection)
        result = connection.execute("DELETE FROM academic_resources WHERE id = ? AND owner_id = ?",
                                    (resource_id, user["id"]))
        if result.rowcount != 1:
            abort(404)
    return redirect(url_for("dashboard", resource="deleted", _anchor="library"), code=303)
