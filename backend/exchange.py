from io import BytesIO
import sqlite3

from flask import Blueprint, abort, g, redirect, render_template, request, send_file, url_for
from PIL import Image, ImageOps, UnidentifiedImageError

from .db import db, write_transaction
from .notifications import notify
from .security import login_required, require_current_user

bp = Blueprint("exchange", __name__)
CATEGORIES = ("Books", "Electronics", "School Supplies", "Clothing", "Sports", "Other")
CONDITIONS = ("New", "Like new", "Good", "Used")
TABS = ("explore", "publish", "myItems", "received", "sent")
LISTING_COLUMNS = """l.id, l.title, l.description, l.category, l.condition, l.exchanged,
                     l.owner_id, l.image IS NOT NULL AS has_image"""


def item_image(upload):
    if not upload or not upload.filename:
        return None
    content = upload.read(4 * 1024 * 1024 + 1)
    if len(content) > 4 * 1024 * 1024:
        abort(400, "Choose an image no larger than 4 MB.")
    try:
        with Image.open(BytesIO(content), formats=["JPEG", "PNG", "WEBP"]) as image:
            if image.width * image.height > 20_000_000:
                abort(400, "Choose an image with fewer than 20 megapixels.")
            clean = ImageOps.exif_transpose(image).convert("RGB")
            clean.thumbnail((1200, 1200))
            output = BytesIO()
            clean.save(output, format="JPEG", quality=84)
            return output.getvalue()
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, ValueError):
        abort(400, "Choose a valid JPEG, PNG, or WebP image.")


def valid_id(form_name):
    value = request.form.get(form_name, type=int)
    if value is None or not 0 < value < 2**63:
        abort(400, "Select a valid item or proposal.")
    return value


def contact_choice(connection, user):
    choice = request.form.get("contact", "")
    if choice == "":
        return None
    if choice == "email":
        return user["email"]
    if choice == "phone":
        phone = connection.execute(
            "SELECT phone_number FROM users WHERE id = ?", (user["id"],),
        ).fetchone()["phone_number"]
        if phone:
            return phone
    abort(400, "Choose a contact detail available in your profile.")


def close_competing(connection, item_ids, ignored_proposal, message):
    first, second = item_ids
    competing = connection.execute(
        """UPDATE proposals SET status = 'CLOSED', sender_contact = NULL
           WHERE id <> ? AND status = 'PENDING' AND (listing_id IN (?, ?) OR offer_id IN (?, ?))
           RETURNING sender_id, recipient_id""", (ignored_proposal, first, second, first, second),
    ).fetchall()
    for participant in {value for row in competing for value in row}:
        notify(connection, participant, "EXCHANGE", message)


@login_required
def index():
    tab = request.args.get("tab", "explore")
    if tab == "notifications":
        return redirect(url_for("notifications.index", category="EXCHANGE"))
    if tab not in TABS:
        abort(404)
    user_id = g.user["id"]
    query = request.args.get("q", "").strip()[:100]
    before = request.args.get("before", 2**63 - 1, type=int)
    if not 0 < before < 2**63:
        abort(400)
    rows = []
    own = []
    if tab in {"explore", "myItems"}:
        own = db().execute("SELECT id, title FROM listings WHERE owner_id = ? AND exchanged = 0 ORDER BY title",
                           (user_id,)).fetchall()
        if tab == "explore":
            rows = db().execute(
                f"""SELECT {LISTING_COLUMNS} FROM listings l JOIN users u ON u.id = l.owner_id
                    WHERE u.status = 'ACTIVE' AND l.owner_id <> ? AND l.exchanged = 0 AND l.id < ?
                    AND (instr(lower(l.title), lower(?)) OR instr(lower(l.description), lower(?))
                         OR instr(lower(l.category), lower(?))) ORDER BY l.id DESC LIMIT 25""",
                (user_id, before, query, query, query),
            ).fetchall()
        else:
            rows = db().execute(
                f"SELECT {LISTING_COLUMNS} FROM listings l WHERE owner_id = ? AND l.id < ? ORDER BY l.id DESC LIMIT 25",
                (user_id, before),
            ).fetchall()
    if tab in {"received", "sent"}:
        rows = db().execute(
            """SELECT p.id, p.status, target.title AS requested, offer.title AS offered,
               CASE WHEN other.status = 'ACTIVE' AND p.status = 'ACCEPTED'
                         AND p.sender_contact IS NOT NULL AND p.recipient_contact IS NOT NULL
                    THEN CASE WHEN p.sender_id = :me THEN p.recipient_contact ELSE p.sender_contact END
               END AS shared_contact,
               CASE WHEN other.status = 'ACTIVE' AND p.status = 'ACCEPTED'
                         AND p.sender_contact IS NOT NULL AND p.recipient_contact IS NOT NULL
                    THEN other.first_name || ' ' || other.last_name END AS shared_name,
               CASE WHEN p.sender_id = :me THEN p.sender_contact IS NOT NULL
                    ELSE p.recipient_contact IS NOT NULL END AS sharing
               FROM proposals p JOIN listings target ON p.listing_id = target.id
               JOIN listings offer ON p.offer_id = offer.id
               JOIN users other ON other.id = CASE WHEN p.sender_id = :me THEN p.recipient_id ELSE p.sender_id END
               WHERE p.id < :before AND
                     ((:mode = 'sent' AND p.sender_id = :me) OR (:mode = 'received' AND p.recipient_id = :me))
               ORDER BY p.id DESC LIMIT 25""",
            {"me": user_id, "mode": tab, "before": before},
        ).fetchall()
    has_phone = db().execute("SELECT phone_number IS NOT NULL FROM users WHERE id = ?", (user_id,)).fetchone()[0]
    return render_template("marketplace.html", tab=tab, rows=rows[:24], more=len(rows) > 24, own=own,
                           query=query, has_phone=has_phone, categories=CATEGORIES, conditions=CONDITIONS)


@bp.get("/marketplace/images/<int:item_id>")
@login_required
def image(item_id):
    if item_id >= 2**63:
        abort(404)
    row = db().execute(
        """SELECT l.image FROM listings l JOIN users u ON u.id = l.owner_id
           WHERE l.id = ? AND l.image IS NOT NULL AND
           (l.owner_id = ? OR (u.status = 'ACTIVE' AND l.exchanged = 0))""",
        (item_id, g.user["id"]),
    ).fetchone()
    if row is None:
        abort(404)
    return send_file(BytesIO(row["image"]), mimetype="image/jpeg")


@bp.post("/marketplace/publish")
@login_required
def publish():
    title = request.form.get("title", "").strip()
    description = request.form.get("description", "").strip()
    category = request.form.get("category")
    condition = request.form.get("condition")
    if not 1 <= len(title) <= 100 or not 1 <= len(description) <= 1500:
        abort(400, "Enter a title and description within the form limits.")
    if category not in CATEGORIES or condition not in CONDITIONS:
        abort(400, "Select a valid category and condition.")
    image_data = item_image(request.files.get("image"))
    with write_transaction() as connection:
        user = require_current_user(connection)
        active_count = connection.execute(
            "SELECT COUNT(*) FROM listings WHERE owner_id = ? AND exchanged = 0", (user["id"],),
        ).fetchone()[0]
        if active_count >= 50:
            abort(409, "You have reached the limit of 50 active listings.")
        connection.execute(
            "INSERT INTO listings (owner_id, title, description, category, condition, image) VALUES (?, ?, ?, ?, ?, ?)",
            (user["id"], title, description, category, condition, image_data),
        )
    return redirect(url_for("marketplace", tab="myItems", result="published"), code=303)


@bp.post("/marketplace/withdraw")
@login_required
def withdraw():
    item_id = valid_id("listing")
    with write_transaction() as connection:
        user = require_current_user(connection)
        changed = connection.execute(
            "UPDATE listings SET exchanged = 1 WHERE id = ? AND owner_id = ? AND exchanged = 0",
            (item_id, user["id"]),
        )
        if changed.rowcount != 1:
            abort(404)
        close_competing(connection, (item_id, item_id), 0, "A proposal closed because a listing was withdrawn.")
    return redirect(url_for("marketplace", tab="myItems", result="withdrawn"), code=303)


@bp.post("/marketplace/propose")
@login_required
def propose():
    listing_id = valid_id("listing")
    offer_id = valid_id("offer")
    with write_transaction() as connection:
        user = require_current_user(connection)
        items = connection.execute(
            """SELECT l.id, l.title, l.owner_id FROM listings l JOIN users u ON l.owner_id = u.id
               WHERE l.id IN (?, ?) AND l.exchanged = 0 AND u.status = 'ACTIVE'""",
            (listing_id, offer_id),
        ).fetchall()
        found = {item["id"]: item for item in items}
        if len(found) != 2 or found[offer_id]["owner_id"] != user["id"] or found[listing_id]["owner_id"] == user["id"]:
            abort(409, "Exchange offers require your own available item and another student's available item.")
        target = found[listing_id]
        contact = contact_choice(connection, user)
        try:
            connection.execute(
                """INSERT INTO proposals (listing_id, offer_id, sender_id, recipient_id, sender_contact)
                   VALUES (?, ?, ?, ?, ?)""",
                (listing_id, offer_id, user["id"], target["owner_id"], contact),
            )
        except sqlite3.IntegrityError as error:
            if str(error) != "UNIQUE constraint failed: proposals.listing_id, proposals.offer_id":
                raise
            abort(409, "A proposal for these items is already pending.")
        notify(connection, target["owner_id"], "EXCHANGE", f"New proposal for {target['title']}.")
    return redirect(url_for("marketplace", tab="sent", result="sent"), code=303)


@bp.post("/marketplace/decision")
@login_required
def decision():
    proposal_id = valid_id("proposal")
    action = request.form.get("action")
    if action not in {"accept", "reject"}:
        abort(400)
    with write_transaction() as connection:
        user = require_current_user(connection)
        proposal = connection.execute(
            """SELECT p.*, l.title, u.status AS sender_status FROM proposals p
               JOIN listings l ON l.id = p.listing_id JOIN users u ON u.id = p.sender_id
               WHERE p.id = ? AND p.recipient_id = ?""", (proposal_id, user["id"]),
        ).fetchone()
        if proposal is None:
            abort(404)
        if proposal["status"] != "PENDING":
            abort(409, "This proposal has already been resolved.")
        status = "REJECTED"
        if action == "accept":
            if proposal["sender_status"] != "ACTIVE":
                abort(409, "The student who made this offer is unavailable.")
            contact = contact_choice(connection, user)
            ids = (proposal["listing_id"], proposal["offer_id"])
            changed = connection.execute(
                "UPDATE listings SET exchanged = 1 WHERE id IN (?, ?) AND exchanged = 0", ids,
            )
            if changed.rowcount != 2:
                abort(409, "One of these items is no longer available.")
            close_competing(connection, ids, proposal_id, "A proposal closed because an item was exchanged.")
            connection.execute("UPDATE proposals SET recipient_contact = ? WHERE id = ?", (contact, proposal_id))
            status = "ACCEPTED"
        if status == "REJECTED":
            connection.execute("UPDATE proposals SET sender_contact = NULL WHERE id = ?", (proposal_id,))
        connection.execute("UPDATE proposals SET status = ? WHERE id = ?", (status, proposal_id))
        notify(connection, proposal["sender_id"], "EXCHANGE", f"Your proposal for {proposal['title']} was {status.lower()}.")
    return redirect(url_for("marketplace", tab="received", result=status.lower()), code=303)


@bp.post("/marketplace/revoke-contact")
@login_required
def revoke_contact():
    proposal_id = valid_id("proposal")
    with write_transaction() as connection:
        user = require_current_user(connection)
        result = connection.execute(
            """UPDATE proposals SET sender_contact = CASE WHEN sender_id = :me THEN NULL ELSE sender_contact END,
               recipient_contact = CASE WHEN recipient_id = :me THEN NULL ELSE recipient_contact END
               WHERE id = :proposal AND (sender_id = :me OR recipient_id = :me)""",
            {"me": user["id"], "proposal": proposal_id},
        )
        if result.rowcount != 1:
            abort(404)
    return redirect(url_for("marketplace", tab="sent" if request.form.get("tab") == "sent" else "received",
                            result="revoked"), code=303)
