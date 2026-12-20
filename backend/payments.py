"""One-time confirmations for the Campus Wallet tracker."""
import io
import secrets
import time

from flask import Blueprint, abort, current_app, g, render_template, request, send_file, url_for

from .db import db, write_transaction
from .security import digest, login_required, require_current_user
from .wallet import campus_today, millimes, summary

bp = Blueprint("payments", __name__, url_prefix="/wallet/payments")
phone = Blueprint("phone", __name__)
LIFETIME = 300


def qr_encoder():
    # An older deployment can still serve the site and four-digit payments.
    try:
        import qrcode
    except ModuleNotFoundError as error:
        if error.name != "qrcode":
            raise
        return None
    return qrcode


def phone_link(token):
    base = current_app.config.get("PHONE_ORIGIN") or request.host_url.rstrip("/")
    return base + url_for("phone.review", token=token)


@bp.post("")
@login_required
def start():
    method = request.form.get("method")
    amount = millimes(request.form.get("amount"))
    if not amount or method not in ("qr", "code"):
        abort(400)
    if method == "qr" and qr_encoder() is None:
        return {"error": "QR codes are unavailable. Choose the 4-digit code instead."}, 503
    now = int(time.time())
    code = f"{secrets.randbelow(10000):04d}" if method == "code" else None
    token = secrets.token_urlsafe(9 if code else 32)
    with write_transaction() as connection:
        user = require_current_user(connection)
        if amount > summary(connection, user["id"])["balance"]:
            return {"error": "Your wallet balance is too low for this payment."}, 409
        connection.execute("DELETE FROM wallet_payments WHERE expires_at <= ?", (now,))
        connection.execute(
            "UPDATE wallet_payments SET state = 'cancelled' WHERE session_hash = ? AND state = 'pending'",
            (g.session["token_hash"],),
        )
        connection.execute(
            """INSERT INTO wallet_payments (token_hash, session_hash, amount_millimes, code_hash, expires_at)
               VALUES (?, ?, ?, ?, ?)""",
            (digest(token), g.session["token_hash"], amount, digest(token + code) if code else None, now + LIFETIME),
        )
    return dict(link=phone_link(token), code=code, seconds=LIFETIME,
                status=url_for("payments.status", token=token),
                qr=url_for("payments.qr", token=token) if not code else None)


def owner_payment(connection, token):
    row = connection.execute(
        "SELECT * FROM wallet_payments WHERE token_hash = ? AND session_hash = ?",
        (digest(token), g.session["token_hash"]),
    ).fetchone()
    if not row:
        abort(404)
    return row


def state(row):
    if row["state"] == "pending" and row["expires_at"] <= int(time.time()):
        return "expired"
    return row["state"]


@bp.get("/<token>/qr")
@login_required
def qr(token):
    row = owner_payment(db(), token)
    if row["code_hash"] or state(row) != "pending":
        abort(404)
    image = io.BytesIO()
    encoder = qr_encoder()
    if encoder is None:
        abort(503)
    encoder.make(phone_link(token)).save(image, format="PNG")
    image.seek(0)
    return send_file(image, mimetype="image/png")


@bp.route("/<token>", methods=["GET", "POST"])
@login_required
def status(token):
    if request.method == "GET":
        return dict(state=state(owner_payment(db(), token)))
    if request.form.get("action") != "cancel":
        abort(400)
    with write_transaction() as connection:
        require_current_user(connection)
        row = owner_payment(connection, token)
        if state(row) == "pending":
            connection.execute("UPDATE wallet_payments SET state = 'cancelled' WHERE token_hash = ?", (digest(token),))
            return dict(state="cancelled")
        return dict(state=state(row))


@phone.route("/pay/<token>", methods=["GET", "POST"])
def review(token):
    with write_transaction() as connection:
        payment = connection.execute(
            """SELECT p.*, s.user_id FROM wallet_payments p
               JOIN sessions s ON s.token_hash = p.session_hash JOIN users u ON u.id = s.user_id
               WHERE p.token_hash = ? AND s.expires_at > ? AND u.status = 'ACTIVE'""",
            (digest(token), int(time.time())),
        ).fetchone()
        if not payment:
            return render_template("payment.html", stage="expired"), 410
        stage = state(payment)
        error = None
        if stage == "pending":
            stage, error = process_review(connection, payment, token)
    return render_template("payment.html", stage=stage, error=error,
                           amount=f'{payment["amount_millimes"] / 1000:.3f}')


def process_review(connection, payment, token):
    key = payment["token_hash"]
    session = g.session["token_hash"] if g.session else None
    action = request.form.get("action") if request.method == "POST" else None
    if payment["code_hash"] and (not session or payment["verified_session"] != session):
        if action != "verify":
            return "code", None
        code = request.form.get("code", "")
        if not secrets.compare_digest(digest(token + code), payment["code_hash"]):
            if payment["attempts"] >= 4:
                connection.execute("UPDATE wallet_payments SET state = 'cancelled' WHERE token_hash = ?", (key,))
                return "cancelled", None
            connection.execute("UPDATE wallet_payments SET attempts = attempts + 1 WHERE token_hash = ?", (key,))
            return "code", "Incorrect code. Try again."
        connection.execute("UPDATE wallet_payments SET verified_session = ? WHERE token_hash = ?", (session, key))
        return "review", None
    if action not in ("confirm", "decline"):
        return "review", None
    result = "declined"
    if action == "confirm":
        user_id = payment["user_id"]
        amount = payment["amount_millimes"]
        if summary(connection, user_id)["balance"] >= amount:
            connection.execute(
                """INSERT INTO wallet_transactions (user_id, description, amount_millimes, recorded_on)
                   VALUES (?, ?, ?, ?)""", (user_id, "Wallet payment", -amount, campus_today().isoformat()),
            )
            result = "paid"
    connection.execute("UPDATE wallet_payments SET state = ? WHERE token_hash = ?", (result, key))
    return result, None
