import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, g, request

from .db import db, write_transaction
from .security import login_required, require_current_user

bp = Blueprint("wallet", __name__, url_prefix="/wallet")
PAGE_SIZE = 5


def campus_today():
    return datetime.now(timezone(timedelta(hours=1))).date()


def parse_day(value):
    try:
        day = date.fromisoformat(value)
        if day.isoformat() == value:
            return day
    except (TypeError, ValueError):
        pass
    abort(400, "Enter a valid calendar date.")


def period_bounds(period, today):
    first = today.replace(day=1)
    if period == "all":
        return None, None
    if period == "today":
        return today, today
    if period == "week":
        return today - timedelta(days=6), today
    if period == "month":
        return first, today
    if period == "previous":
        end = first - timedelta(days=1)
        return end.replace(day=1), end
    if period == "custom":
        start = parse_day(request.args.get("from"))
        end = parse_day(request.args.get("to"))
        if start > end:
            abort(400, "The start date must come before or on the end date.")
        return start, end
    abort(400, "Choose a valid period.")


def summary(connection, user_id):
    totals = connection.execute(
        """SELECT COUNT(*) AS count,
                  COALESCE(MAX(ABS(amount_millimes)), 0) AS max_millimes,
                  COALESCE(SUM(CASE WHEN amount_millimes < 0 THEN -amount_millimes END), 0) AS expenses,
                  COALESCE(SUM(CASE WHEN amount_millimes > 0 THEN amount_millimes END), 0) AS recharges,
                  COALESCE((SELECT SUM(opening_millimes) FROM wallet_imports WHERE user_id = ?), 0)
                      + COALESCE(SUM(amount_millimes), 0) AS balance
           FROM wallet_transactions WHERE user_id = ?""", (user_id, user_id),
    ).fetchone()
    return dict(totals)


@bp.get("/transactions")
@login_required
def history():
    user_id = g.user["id"]
    page = request.args.get("page", 1, type=int)
    start, end = period_bounds(request.args.get("period", "all"), campus_today())
    where = "user_id = ?"
    params = [user_id]
    if start:
        where += " AND recorded_on BETWEEN ? AND ?"
        params.extend([start.isoformat(), end.isoformat()])
    filtered = "min_amount" in request.args or "max_amount" in request.args
    if filtered:
        low = request.args.get("min_amount", type=int)
        high = request.args.get("max_amount", type=int)
        if low is None or high is None or not 0 <= low <= high <= 10**12:
            abort(400, "Choose a valid amount range in millimes.")
        where += " AND ABS(amount_millimes) BETWEEN ? AND ?"
        params.extend([low, high])

    # Read the total and the page from the same snapshot, even during a concurrent write.
    with db() as connection:
        connection.execute("BEGIN")
        totals = summary(connection, user_id)
        maximum = totals.pop("max_millimes")
        count = totals["count"]
        if start or filtered:
            count = connection.execute(f"SELECT COUNT(*) FROM wallet_transactions WHERE {where}", params).fetchone()[0]
        pages = (count + PAGE_SIZE - 1) // PAGE_SIZE
        page = max(1, min(page, pages))
        rows = connection.execute(
            f"""SELECT CASE WHEN request_id IS NULL AND amount_millimes > 0 AND description = ?
                            THEN ? ELSE description END AS description,
                       amount_millimes, recorded_on FROM wallet_transactions
                WHERE {where} ORDER BY recorded_on DESC, id DESC LIMIT ? OFFSET ?""",
            ["Virtual card top-up", "Card top-up", *params, PAGE_SIZE, (page - 1) * PAGE_SIZE],
        ).fetchall()
    return dict(summary=totals, max_millimes=maximum, transactions=[dict(row) for row in rows], total=count,
                page=page, pages=pages, page_size=PAGE_SIZE)


def millimes(value, importing=False):
    try:
        number = Decimal(str(value))
        if number.is_finite() and 0 <= number <= (1_000_000_000 if importing else 1_000_000):
            scaled = number * 1000
            if importing or scaled == scaled.to_integral_value():
                return round(scaled)
    except InvalidOperation:
        pass
    abort(400, "Enter a valid TND amount with up to three decimal places.")


def transaction(fields, importing=False):
    if not isinstance(fields, dict):
        abort(400)
    description = fields.get("description")
    kind = fields.get("type")
    amount = millimes(fields.get("amount"), importing)
    if not isinstance(description, str) or not description.strip() or (not importing and len(description) > 100):
        abort(400, "Enter a transaction description.")
    if kind not in ("income", "expense") or not amount:
        abort(400, "Choose a transaction type and an amount above zero.")
    return description.strip(), amount if kind == "income" else -amount


@bp.post("/transactions")
@login_required
def record():
    description, amount = transaction(request.form)
    key = request.form.get("request_id", "")
    if not re.fullmatch(r"[a-f0-9-]{36}", key):
        abort(400)
    with write_transaction() as connection:
        user_id = require_current_user(connection)["id"]
        previous = connection.execute(
            "SELECT description, amount_millimes FROM wallet_transactions WHERE user_id = ? AND request_id = ?",
            (user_id, key),
        ).fetchone()
        if previous:
            if tuple(previous) != (description, amount):
                abort(409)
            return "", 204
        if amount < 0 and summary(connection, user_id)["balance"] + amount < 0:
            return {"error": "This expense exceeds your tracked balance. Record a recharge first."}, 409
        connection.execute(
            """INSERT INTO wallet_transactions (user_id, description, amount_millimes, recorded_on, request_id)
               VALUES (?, ?, ?, ?, ?)""", (user_id, description, amount, campus_today().isoformat(), key),
        )
    return "", 204


def selected_card(connection, user_id):
    card_id = request.form.get("card_id", "")
    if not re.fullmatch(r"[1-9][0-9]{0,17}", card_id):
        abort(400)
    card = connection.execute(
        "SELECT id, expiry, revision FROM wallet_saved_cards WHERE user_id = ? AND id = ?",
        (user_id, int(card_id)),
    ).fetchone()
    if not card or card["revision"] != request.form.get("revision", type=int):
        abort(409, "Card changed or unavailable. Reopen the wallet.")
    return card


@bp.get("/demo-card")
@login_required
def demo_card():
    user_id = g.user["id"]
    with db() as connection:
        connection.execute("BEGIN")
        cards = connection.execute(
            "SELECT id, demo_number, alias, expiry, revision FROM wallet_saved_cards WHERE user_id = ? ORDER BY id DESC",
            (user_id,),
        ).fetchall()
        return dict(cards=[dict(card) for card in cards], balance=summary(connection, user_id)["balance"],
                    today=campus_today().isoformat()), 200, {"Cache-Control": "no-store"}


@bp.post("/demo-card/register")
@login_required
def register_demo_card():
    number = request.form.get("demo_number", "")
    alias = request.form.get("alias", "").strip()
    expiry = request.form.get("expiry", "")
    today = campus_today()
    if not re.fullmatch(r"DEMO-[0-9]{8}", number):
        return {"error": "Use a fictional card ID with eight digits."}, 400
    if not 2 <= len(alias) <= 40 or not all(c.isalpha() or c in " '-" for c in alias) or not any(c.isalpha() for c in alias):
        return {"error": "Use a fictional name with letters, spaces, hyphens or apostrophes."}, 400
    if (not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", expiry)
            or not today.strftime("%Y-%m") <= expiry <= f"{today.year + 10}-12"):
        return {"error": "Choose a valid expiry month and year."}, 400
    with write_transaction() as connection:
        user_id = require_current_user(connection)["id"]
        card = selected_card(connection, user_id) if "card_id" in request.form else None
        if connection.execute(
            "SELECT 1 FROM wallet_saved_cards WHERE user_id = ? AND demo_number = ? AND id != ?",
            (user_id, number, card["id"] if card else 0),
        ).fetchone():
            return {"error": "This card is already saved."}, 409
        if card:
            connection.execute(
                """UPDATE wallet_saved_cards SET demo_number = ?, alias = ?, expiry = ?, revision = revision + 1
                   WHERE user_id = ? AND id = ?""", (number, alias, expiry, user_id, card["id"]),
            )
        else:
            connection.execute(
                "INSERT INTO wallet_saved_cards (user_id, demo_number, alias, expiry) VALUES (?, ?, ?, ?)",
                (user_id, number, alias, expiry),
            )
    return "", 204


@bp.post("/demo-card/delete")
@login_required
def delete_demo_card():
    if request.form.get("confirm") != "delete":
        abort(400)
    with write_transaction() as connection:
        user_id = require_current_user(connection)["id"]
        card = selected_card(connection, user_id)
        connection.execute("DELETE FROM wallet_saved_cards WHERE user_id = ? AND id = ?", (user_id, card["id"]))
    return "", 204


@bp.post("/demo-card")
@login_required
def demo_recharge():
    amount = millimes(request.form.get("amount"))
    if not 0 < amount <= 500_000 or amount % 1000 or request.form.get("confirm") != "yes":
        abort(400)
    with write_transaction() as connection:
        user_id = require_current_user(connection)["id"]
        day = campus_today().isoformat()
        card = selected_card(connection, user_id)
        if card["expiry"] < day[:7]:
            return {"error": "Add a valid virtual card first."}, 409
        if request.form.get("balance", type=int) != summary(connection, user_id)["balance"]:
            return {"error": "Your wallet or card changed. Reopen the top-up window to review it."}, 409
        # Invalidate the confirmation even if later expenses restore the same balance.
        connection.execute("UPDATE wallet_saved_cards SET revision = revision + 1 WHERE user_id = ? AND id = ?",
                           (user_id, card["id"]))
        connection.execute(
            """INSERT INTO wallet_transactions (user_id, description, amount_millimes, recorded_on)
               VALUES (?, ?, ?, ?)""", (user_id, "Card top-up", amount, day),
        )
    return "", 204


@bp.post("/transactions/clear")
@login_required
def clear_history():
    if request.form.get("confirm") != "delete":
        abort(400)
    with write_transaction() as connection:
        user_id = require_current_user(connection)["id"]
        totals = summary(connection, user_id)
        if totals["count"] != request.form.get("count", type=int):
            return {"error": "Your history changed. Refresh and review it before deleting."}, 409
        # Carry forward only the net balance. Browser import fingerprints are SHA-256 hex.
        connection.execute(
            """INSERT INTO wallet_imports (user_id, fingerprint, opening_millimes)
               VALUES (?, ?, ?) ON CONFLICT(user_id, fingerprint) DO UPDATE SET
               opening_millimes = opening_millimes + excluded.opening_millimes""",
            (user_id, "cleared-history", totals["recharges"] - totals["expenses"]),
        )
        connection.execute("DELETE FROM wallet_transactions WHERE user_id = ?", (user_id,))
    return "", 204


@bp.post("/import")
@login_required
def import_browser():
    try:
        data = json.loads(request.form.get("wallet", ""))
    except (ValueError, RecursionError):
        abort(400)
    if not isinstance(data, dict) or not isinstance(data.get("transactions"), list):
        abort(400)
    balance = millimes(data.get("balance", 0), importing=True)
    rows = []
    for item in data["transactions"]:
        description, amount = transaction(item, importing=True)
        day = parse_day(item["date"]).isoformat() if item.get("date") else None
        rows.append((description, amount, day))
    fingerprint = hashlib.sha256(json.dumps([balance, rows]).encode()).hexdigest()
    opening = balance - sum(row[1] for row in rows)
    with write_transaction() as connection:
        user_id = require_current_user(connection)["id"]
        inserted = connection.execute(
            "INSERT INTO wallet_imports VALUES (?, ?, ?) ON CONFLICT(user_id, fingerprint) DO NOTHING",
            (user_id, fingerprint, opening),
        )
        if inserted.rowcount:
            connection.executemany(
                "INSERT INTO wallet_transactions (user_id, description, amount_millimes, recorded_on) VALUES (?, ?, ?, ?)",
                [(user_id, *row) for row in rows],
            )
    return "", 204
