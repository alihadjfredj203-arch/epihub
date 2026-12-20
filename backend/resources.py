from io import BytesIO
from pathlib import Path
from threading import Lock
from zipfile import BadZipFile, ZipFile
from zlib import error as ZlibError

from flask import Blueprint, abort, g, redirect, render_template, request, send_file, url_for
from PIL import Image
from werkzeug.utils import secure_filename

from .db import db, write_transaction
from .notifications import notify
from .security import login_required, require_current_user

bp = Blueprint("resources", __name__)
KINDS = ("Course", "Tutorial", "Exam", "Correction", "Study guide", "Project", "Other")
OFFICE = {"docx": "word/document.xml", "xlsx": "xl/workbook.xml", "pptx": "ppt/presentation.xml"}
LEGACY_OFFICE = {"doc": "WordDocument", "xls": "Workbook", "ppt": "PowerPoint Document"}
OPEN_DOCUMENT = {"odt": "text", "ods": "spreadsheet", "odp": "presentation"}
IMAGES = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP"}
TEXT = ("txt", "md", "csv", "tex")
FORMATS = ("pdf", *OFFICE, *LEGACY_OFFICE, *OPEN_DOCUMENT, *TEXT, "rtf", "epub", *IMAGES)
PAGE_SIZE = 20
GROUPS = {
    "PDF": ("pdf",), "Documents": ("doc", "docx", "odt", "rtf", "epub"),
    "Slides": ("ppt", "pptx", "odp"), "Spreadsheets": ("xls", "xlsx", "ods", "csv"),
    "Images": tuple(IMAGES), "Text": ("txt", "md", "tex"),
}
ORDERS = {"Newest first": "r.id DESC", "Title A–Z": "casefold(r.title), r.id DESC",
          "Smallest first": "length(r.content), r.id DESC"}
MAX_SIZE = 8 * 1024 * 1024


def valid_document(ext, data):
    if not data or len(data) > MAX_SIZE:
        return False
    try:
        if ext == "pdf":
            return data.startswith(b"%PDF-") and b"%%EOF" in data[-1024:]
        if ext in TEXT:
            return "\x00" not in data.decode("utf-8-sig")
        if ext == "rtf":
            return data.startswith(b"{\\rtf")
        if ext in LEGACY_OFFICE:
            return (data.startswith(bytes.fromhex("D0CF11E0A1B11AE1"))
                    and LEGACY_OFFICE[ext].encode("utf-16le") in data)
        if ext in IMAGES:
            with Image.open(BytesIO(data), formats=[IMAGES[ext]]) as image:
                if image.width * image.height > 20_000_000:
                    return False
                image.verify()
                return True
        if ext in OFFICE or ext in OPEN_DOCUMENT or ext == "epub":
            with ZipFile(BytesIO(data)) as archive:
                names = set(archive.namelist())
                if ext in OFFICE:
                    return "[Content_Types].xml" in names and OFFICE[ext] in names and not any(
                        name.lower().endswith("vbaproject.bin") for name in names)
                if ext == "epub":
                    required, expected = "META-INF/container.xml", b"application/epub+zip"
                else:
                    required = "content.xml"
                    expected = ("application/vnd.oasis.opendocument." + OPEN_DOCUMENT[ext]).encode()
                return (required in names and "mimetype" in names
                        and archive.getinfo("mimetype").file_size == len(expected)
                        and archive.read("mimetype") == expected)
    except (BadZipFile, ZlibError, EOFError, OSError, ValueError, SyntaxError, RuntimeError, Image.DecompressionBombError):
        return False
    return False


def catalogue(user_id):
    level = request.args.get("level", "").strip()[:80]
    mine = request.args.get("scope") == "mine"
    query = request.args.get("resource_q", "").strip()[:100]
    kind = request.args.get("category", "")
    kind = kind if kind in KINDS else ""
    conditions = ["r.owner_id = ?"] if mine else ["r.shared = 1", "u.status = 'ACTIVE'"]
    params = [user_id] if mine else []
    selected = [group for group in GROUPS if group in request.args.getlist("format")]
    order = request.args.get("sort")
    if order not in ORDERS:
        order = "Newest first"
    favourites = request.args.get("favourites") == "1"
    if favourites:
        conditions.append("f.user_id IS NOT NULL")
    if selected:
        extensions = [ext for group in selected for ext in GROUPS[group]]
        conditions.append("r.extension IN (" + ",".join("?" for _ in extensions) + ")")
        params.extend(extensions)
    if level:
        conditions.append("instr(casefold(r.level), ?) > 0")
        params.append(level.casefold())
    if kind:
        conditions.append("r.kind = ?")
        params.append(kind)
    if query:
        conditions.append("instr(casefold(r.title || ' ' || r.subject || ' ' || u.first_name || ' ' || u.last_name || ' ' || r.extension), ?) > 0")
        params.append(query.casefold())
    source = """ FROM academic_resources r JOIN users u ON u.id = r.owner_id
                 LEFT JOIN resource_favourites f ON f.resource_id = r.id AND f.user_id = ?
                 WHERE """ + " AND ".join(conditions)
    params.insert(0, user_id)
    connection = db()
    connection.create_function("casefold", 1, str.casefold)
    total = connection.execute("SELECT COUNT(*)" + source, params).fetchone()[0]
    pages = max(1, (total + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(pages, max(1, request.args.get("resource_page", 1, type=int)))
    rows = connection.execute(
        """SELECT r.id, r.title, r.subject, r.level, r.kind, r.created_at, r.owner_id, r.shared, r.extension,
                  length(r.content) AS size, u.first_name, u.last_name, f.user_id AS favourite""" + source +
        " ORDER BY " + ORDERS[order] + " LIMIT ? OFFSET ?", [*params, PAGE_SIZE, (page - 1) * PAGE_SIZE],
    ).fetchall()
    own_count = connection.execute("SELECT COUNT(*) FROM academic_resources WHERE owner_id = ?", (user_id,)).fetchone()[0]
    return dict(rows=rows, total=total, mine=mine, query=query, level=level, kind=kind, page=page, pages=pages,
                own_count=own_count, kinds=KINDS, formats=FORMATS, groups=GROUPS, selected=selected,
                orders=ORDERS, order=order, favourites=favourites, offset=(page - 1) * PAGE_SIZE)


@bp.get("/resources")
@login_required
def results():
    return render_template("library_results.html", library=catalogue(g.user["id"]))


def library_redirect(message, mine=False):
    return redirect(url_for("dashboard", resource=message, scope="mine" if mine else None, _anchor="library"), code=303)


def document_level():
    level = request.form.get("level", "").strip()
    if len(level) > 80 or "\x00" in level:
        abort(400)
    return level


@bp.post("/resources")
@login_required
def upload():
    level = document_level()
    title = request.form.get("title", "").strip()
    subject = request.form.get("subject", "").strip()
    kind = request.form.get("kind")
    visibility = request.form.get("visibility", "private")
    file = request.files.get("file")
    if (not 1 <= len(title) <= 100 or not 1 <= len(subject) <= 80 or kind not in KINDS
            or file is None or visibility not in ("private", "shared")):
        abort(400, "Enter a title and subject, select a category, and choose a document.")
    ext = Path(file.filename or "").suffix.lower().lstrip(".")
    content = file.read(MAX_SIZE + 1)
    if not valid_document(ext, content):
        abort(400, "Choose a supported document no larger than 8 MB that matches its file extension.")
    with write_transaction() as connection:
        user = require_current_user(connection)
        count, total = connection.execute(
            "SELECT COUNT(*), COALESCE(SUM(length(content)), 0) FROM academic_resources WHERE owner_id = ?",
            (user["id"],),
        ).fetchone()
        if count >= 100 or total + len(content) > 64 * 1024 * 1024:
            abort(409, "Your library is full. Remove a document before uploading another.")
        connection.execute(
            """INSERT INTO academic_resources (owner_id, title, subject, level, kind, content, extension, shared)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (user["id"], title, subject, level, kind, content, ext, visibility == "shared"),
        )
        notify(connection, user["id"], "ACADEMIC", f"Added to your academic library: {title}.")
    return library_redirect("published" if visibility == "shared" else "added", visibility == "private")


@bp.post("/resources/<int:resource_id>/level")
@login_required
def update_level(resource_id):
    if resource_id >= 2**63 or "level" not in request.form:
        abort(400)
    level = document_level()
    with write_transaction() as connection:
        owner = require_current_user(connection)["id"]
        changed = connection.execute(
            "UPDATE academic_resources SET level = ? WHERE id = ? AND owner_id = ?",
            (level, resource_id, owner),
        )
        if not changed.rowcount:
            abort(404)
    return library_redirect("level", True)


@bp.post("/resources/<int:resource_id>/visibility")
@login_required
def visibility(resource_id):
    value = request.form.get("visibility")
    if value not in ("private", "shared") or resource_id >= 2**63:
        abort(400)
    with write_transaction() as connection:
        owner = require_current_user(connection)["id"]
        changed = connection.execute(
            "UPDATE academic_resources SET shared = ? WHERE id = ? AND owner_id = ?",
            (value == "shared", resource_id, owner),
        )
        if not changed.rowcount:
            abort(404)
    return library_redirect("published" if value == "shared" else "private", True)


@bp.post("/resources/<int:resource_id>/favourite")
@login_required
def favourite(resource_id):
    value = request.form.get("saved")
    if resource_id >= 2**63 or value not in ("0", "1"):
        abort(400)
    with write_transaction() as connection:
        user_id = require_current_user(connection)["id"]
        if value == "1":
            if not connection.execute(
                """SELECT 1 FROM academic_resources r JOIN users u ON u.id = r.owner_id
                   WHERE r.id = ? AND (r.owner_id = ? OR (r.shared = 1 AND u.status = 'ACTIVE'))""",
                (resource_id, user_id),
            ).fetchone():
                abort(404)
            connection.execute("INSERT OR IGNORE INTO resource_favourites(resource_id,user_id) VALUES (?,?)",
                               (resource_id, user_id))
        else:
            connection.execute("DELETE FROM resource_favourites WHERE resource_id = ? AND user_id = ?",
                               (resource_id, user_id))
    return "", 204


def accessible_document(resource_id):
    row = None
    if resource_id < 2**63:
        row = db().execute(
            """SELECT r.content, r.title, r.extension FROM academic_resources r
               JOIN users u ON u.id = r.owner_id WHERE r.id = ? AND (r.owner_id = ? OR
               (r.shared = 1 AND u.status = 'ACTIVE'))""",
            (resource_id, g.user["id"]),
        ).fetchone()
    if row is None:
        abort(404)
    return row


# PDFium calls must be serialized within each web worker.
pdf_lock = Lock()


@bp.get("/resources/<int:resource_id>/preview/<int:number>")
@login_required
def preview_page(resource_id, number):
    row = accessible_document(resource_id)
    if row["extension"] != "pdf" or number < 1:
        abort(404)
    import pypdfium2 as pdf

    output = BytesIO()
    try:
        with pdf_lock, pdf.PdfDocument(row["content"]) as document:
            total = len(document)
            if number > total:
                abort(404)
            page = document[number - 1]
            width, height = page.get_size()
            if min(width, height) <= 0:
                abort(422)
            bitmap = page.render(scale=min(1800 / width, 2400 / height, 4))
            try:
                bitmap.to_pil().convert("RGB").save(output, "JPEG", quality=91)
            finally:
                bitmap.close()
    except (pdf.PdfiumError, ValueError, OverflowError, OSError):
        abort(422)
    output.seek(0)
    response = send_file(output, mimetype="image/jpeg")
    response.headers["X-Page-Count"] = str(total)
    return response


@bp.get("/resources/<int:resource_id>")
@login_required
def download(resource_id):
    row = accessible_document(resource_id)
    ext = row["extension"]
    title = secure_filename(row["title"])[:90] or f"epihub-resource-{resource_id}"
    return send_file(BytesIO(row["content"]), mimetype="application/pdf" if ext == "pdf" else "application/octet-stream",
                     as_attachment=True, download_name=f"{title}.{ext}")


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
    return library_redirect("deleted", True)
