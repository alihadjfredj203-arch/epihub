import click
from flask import Blueprint, abort, g, redirect, render_template, request, url_for
from flask.cli import with_appcontext

from .db import db, write_transaction
from .i18n import translate
from .security import login_required, require_current_user

bp = Blueprint("notifications", __name__)
CATEGORIES = {"EXCHANGE": "Exchanges", "ACADEMIC": "Academic", "CAMPUS": "Campus"}


@bp.app_template_filter("notification_text")
def notification_text(message):
    prefix = "You are banned from Community until"
    if message.startswith(prefix + " "):
        return translate(prefix) + message[len(prefix):]
    if message == "You are permanently banned from Community.":
        return translate(message)
    return message


def notify(connection, user_id, category, message):
    return connection.execute(
        "INSERT INTO notifications (user_id, category, message) VALUES (?, ?, ?)",
        (user_id, category, message),
    ).lastrowid


@bp.route("/notifications", methods=["GET", "POST"])
@login_required
def index():
    category = request.args.get("category", "")
    if category and category not in CATEGORIES:
        abort(404)
    if request.method == "POST":
        notification_id = request.form.get("id", type=int)
        if notification_id is None or not 0 < notification_id < 2**63:
            abort(400)
        with write_transaction() as connection:
            user = require_current_user(connection)
            result = connection.execute(
                "UPDATE notifications SET read_at = CASE WHEN read_at IS NULL THEN CURRENT_TIMESTAMP END "
                "WHERE user_id = ? AND id = ?", (user["id"], notification_id),
            )
            if result.rowcount != 1:
                abort(404)
        return redirect(url_for("notifications.index", category=category, state=request.args.get("state", "")), code=303)
    filter_value = request.args.get("state", "")
    after = request.args.get("before", 2**63 - 1, type=int)
    if not 0 < after < 2**63:
        abort(400)
    rows = db().execute(
        "SELECT n.*, a.publication, p.section FROM notifications n "
        "LEFT JOIN feed_activity a ON n.id=a.notification LEFT JOIN publications p ON p.id=a.publication "
        "WHERE n.user_id = ? AND n.id < ? "
        "AND (? = '' OR category = ?) AND (? <> 'unread' OR read_at IS NULL) ORDER BY n.id DESC LIMIT 51",
        (g.user["id"], after, category, category, filter_value),
    ).fetchall()
    return render_template("notifications.html", rows=rows[:50], more=len(rows) > 50,
                           categories=CATEGORIES, category=category, state=filter_value)


@click.command("publish-announcement")
@click.argument("message")
@with_appcontext
def publish_announcement(message):
    """Deliver a campus announcement to current active accounts."""
    message = message.strip()
    if not 1 <= len(message) <= 500:
        raise click.ClickException("Enter an announcement of 1 to 500 characters.")
    with write_transaction() as connection:
        result = connection.execute(
            "INSERT INTO notifications (user_id, category, message) "
            "SELECT id, 'CAMPUS', ? FROM users WHERE status = 'ACTIVE'", (message,),
        )
    click.echo(f"Announcement delivered to {result.rowcount} accounts.")
