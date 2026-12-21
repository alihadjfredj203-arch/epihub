import secrets

from flask import Blueprint, Response, abort, current_app, g, redirect, render_template, request, url_for

from .db import db, write_transaction
from .images import prepare_image
from .security import digest, require_current_user

bp = Blueprint("places", __name__, url_prefix="/places")
CATEGORIES = ("Restaurants", "Cafés", "Entertainment", "Advertising spots", "Landscapes", "Other")
GUEST_COOKIE = "epihub_reviewer"


def field(name, limit):
    value = request.form.get(name, "").strip()
    if not value or len(value) > limit or "\x00" in value:
        abort(400, "Check the required fields and their lengths.")
    return value


@bp.get("")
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
        token = request.cookies.get(GUEST_COOKIE)
        reviews = db().execute(
            """SELECT stars, comment, (user_id = ? OR guest_hash = ?) AS mine FROM place_reviews
               WHERE place_id = ? ORDER BY mine DESC, updated_at DESC""",
            (g.user["id"] if g.user else None, digest(token) if token and not g.user else None, place_id),
        ).fetchall()
    return render_template("places.html", places=places, categories=CATEGORIES,
                           selected=selected, reviews=reviews)


@bp.post("")
def create():
    category = field("category", 40)
    lat = request.form.get("latitude", type=float)
    lng = request.form.get("longitude", type=float)
    if category not in CATEGORIES or lat is None or lng is None or not (
            -90 <= lat <= 90 and -180 <= lng <= 180):
        abort(400, "Choose a category and valid coordinates.")
    values = (field("name", 90), category, field("area", 120), field("description", 600),
              lat, lng, prepare_image(request.files.get("photo")))
    with write_transaction() as connection:
        if g.user:
            require_current_user(connection)
        place_id = connection.execute(
            """INSERT INTO places(name, category, area, description, latitude, longitude, photo)
               VALUES (?, ?, ?, ?, ?, ?, ?)""", values,
        ).lastrowid
    return redirect(url_for(".index", place=place_id), 303)


@bp.get("/<int:place_id>/photo")
def photo(place_id):
    row = db().execute("SELECT photo FROM places WHERE id = ?", (place_id,)).fetchone()
    if not row or not row["photo"]:
        abort(404)
    return Response(row["photo"], mimetype="image/jpeg")


@bp.post("/<int:place_id>/reviews")
def review(place_id):
    stars = request.form.get("stars", type=int)
    if stars not in range(6):
        abort(400, "Select a rating from 0 to 5.")
    comment = field("comment", 1000)
    token = request.cookies.get(GUEST_COOKIE)
    new_guest = not g.user and not token
    if new_guest:
        token = secrets.token_urlsafe(32)
    with write_transaction() as connection:
        user_id = require_current_user(connection)["id"] if g.user else None
        if not connection.execute("SELECT 1 FROM places WHERE id = ?", (place_id,)).fetchone():
            abort(404)
        connection.execute(
            """INSERT INTO place_reviews(place_id, user_id, guest_hash, stars, comment)
               VALUES (?, ?, ?, ?, ?)
               ON CONFLICT DO UPDATE SET stars = excluded.stars,
                   comment = excluded.comment, updated_at = CURRENT_TIMESTAMP""",
            (place_id, user_id, None if g.user else digest(token), stars, comment),
        )
    response = redirect(url_for(".index", place=place_id), 303)
    if new_guest:
        response.set_cookie(GUEST_COOKIE, token, max_age=31536000, httponly=True,
                            secure=current_app.config["SECURE_COOKIES"], samesite="Lax")
    return response
