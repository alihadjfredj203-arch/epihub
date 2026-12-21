import re

from flask import Blueprint, Response, abort, g, redirect, render_template, request, url_for

from .db import db, write_transaction
from .images import prepare_image
from .security import login_required, require_current_user

bp = Blueprint("places", __name__, url_prefix="/places")
CATEGORIES = ("Restaurants", "Cafés", "Entertainment", "Advertising spots", "Landscapes", "Other")


def field(name, limit):
    value = request.form.get(name, "").strip()
    if not value or len(value) > limit or "\x00" in value:
        abort(400, "Check the required fields and their lengths.")
    return value


@bp.get("")
@login_required
def index():
    places = db().execute(
        """SELECT p.id, name, category, area, description, latitude, longitude,
                  photo IS NOT NULL AS has_photo, AVG(stars) AS average, COUNT(stars) AS total
           FROM places p LEFT JOIN place_reviews r ON p.id = r.place_id
           GROUP BY p.id ORDER BY p.id DESC"""
    ).fetchall()
    selected = None
    reviews = []
    if "place" in request.args:
        place_id = request.args.get("place", type=int)
        selected = next((p for p in places if p["id"] == place_id), None)
        if not selected:
            abort(404)
        reviews = db().execute(
            """SELECT stars, comment, user_id = ? AS mine FROM place_reviews
               WHERE place_id = ? ORDER BY mine DESC, updated_at DESC""",
            (g.user["id"], place_id),
        ).fetchall()
    return render_template("places.html", places=places, categories=CATEGORIES,
                           selected=selected, reviews=reviews)


@bp.post("")
@login_required
def create():
    category = field("category", 40)
    pair = re.fullmatch(r"([+-]?[0-9]+(?:\.[0-9]+)?)\s*,\s*([+-]?[0-9]+(?:\.[0-9]+)?)",
                        field("coordinates", 64))
    if not pair:
        abort(400, "Enter coordinates like 35.8256, 10.63699.")
    lat, lng = map(float, pair.groups())
    if category not in CATEGORIES or not (-90 <= lat <= 90 and -180 <= lng <= 180):
        abort(400, "Choose a category and valid coordinates.")
    values = (field("name", 90), category, field("area", 120), field("description", 600),
              lat, lng, prepare_image(request.files.get("photo")))
    with write_transaction() as connection:
        require_current_user(connection)
        place_id = connection.execute(
            """INSERT INTO places(name, category, area, description, latitude, longitude, photo)
               VALUES (?, ?, ?, ?, ?, ?, ?)""", values,
        ).lastrowid
    return redirect(url_for(".index", place=place_id), 303)


@bp.get("/<int:place_id>/photo")
@login_required
def photo(place_id):
    row = db().execute("SELECT photo FROM places WHERE id = ?", (place_id,)).fetchone()
    if not row or not row["photo"]:
        abort(404)
    return Response(row["photo"], mimetype="image/jpeg")


@bp.post("/<int:place_id>/reviews")
@login_required
def review(place_id):
    stars = request.form.get("stars", type=int)
    if stars not in range(6):
        abort(400, "Select a rating from 0 to 5.")
    comment = field("comment", 1000)
    with write_transaction() as connection:
        user_id = require_current_user(connection)["id"]
        if not connection.execute("SELECT 1 FROM places WHERE id = ?", (place_id,)).fetchone():
            abort(404)
        connection.execute(
            """INSERT INTO place_reviews(place_id, user_id, stars, comment)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(place_id, user_id) DO UPDATE SET stars = excluded.stars,
                   comment = excluded.comment, updated_at = CURRENT_TIMESTAMP""",
            (place_id, user_id, stars, comment),
        )
    return redirect(url_for(".index", place=place_id), 303)
