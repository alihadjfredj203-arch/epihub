import os
from pathlib import Path

import click
from flask import Flask, g, render_template, request, send_from_directory
from werkzeug.exceptions import HTTPException

from . import auth, exchange, notifications, resources, security, users, wallet
from .bootstrap import init_super_admin
from .db import close_db, db, init_db
from . import admin_chat, i18n, moderation, payments, places, schedule, social

ROOT = Path(__file__).resolve().parent.parent


def create_app(config=None):
    app = Flask(
        __name__, static_folder=None, template_folder=str(ROOT / "pages"),
        instance_path=str(ROOT / "instance"),
    )
    old_database = ROOT / "instance" / "campushub.sqlite3"
    default_database = old_database if old_database.is_file() else ROOT / "instance" / "epihub.sqlite3"
    app.config.update(
        DATABASE=os.environ.get("EPIHUB_DATABASE", os.environ.get(
            "CAMPUSHUB_DATABASE", str(default_database))),
        SECURE_COOKIES=os.environ.get("EPIHUB_LOCAL_HTTP", os.environ.get("CAMPUSHUB_LOCAL_HTTP")) != "1",
        TRUSTED_HOSTS=os.environ.get("EPIHUB_TRUSTED_HOSTS", os.environ.get(
            "CAMPUSHUB_TRUSTED_HOSTS", "localhost,127.0.0.1")).split(","),
        MAX_CONTENT_LENGTH=16 * 1024,
        SUPER_ADMIN_ID=os.environ.get("EPIHUB_SUPER_ADMIN_ID"),
    )
    if config is not None:
        app.config.update(config)
    Path(app.config["DATABASE"]).resolve().parent.mkdir(parents=True, exist_ok=True)

    app.teardown_appcontext(close_db)
    i18n.install(app)
    with app.app_context():
        init_db()

    @app.before_request
    def upload_limits():
        if request.endpoint == "wallet.import_browser":
            request.max_content_length = 12 * 1024 * 1024
            request.max_form_memory_size = request.max_content_length
        limits = {"auth.register": 4, "exchange.publish": 4, "users.upload_photo": 4, "resources.upload": 8, "schedule.analyze": 10,
                  "social.compose": 12 + social.VIDEO_MB, "places.create": 4}
        if request.blueprint == "schedule":
            request.max_content_length = 512 * 1024
            request.max_form_memory_size = request.max_content_length
        if request.endpoint in limits:
            request.max_content_length = limits[request.endpoint] * 1024 * 1024 + 32 * 1024

    app.before_request(security.load_session)
    app.before_request(security.isolate_admin_portal)
    app.before_request(security.protect_post)
    app.after_request(security.apply_session_cookie)
    app.add_template_global(security.csrf_token, "csrf_token")
    app.register_blueprint(auth.bp)
    app.register_blueprint(users.bp)
    app.register_blueprint(admin_chat.bp)
    app.register_blueprint(social.bp)
    app.register_blueprint(moderation.bp)
    app.register_blueprint(exchange.bp)
    app.register_blueprint(notifications.bp)
    app.register_blueprint(resources.bp)
    app.register_blueprint(wallet.bp)
    app.register_blueprint(payments.bp)
    app.register_blueprint(payments.phone)
    app.register_blueprint(schedule.bp)
    app.register_blueprint(places.bp)
    app.add_url_rule("/pages/marketplace.html", "marketplace", exchange.index)
    app.cli.add_command(init_super_admin)
    app.cli.add_command(notifications.publish_announcement)

    @app.context_processor
    def unread_badge():
        user = g.get("user")
        count = db().execute("SELECT COUNT(*) FROM notifications WHERE user_id = ? AND read_at IS NULL",
                             (user["id"],)).fetchone()[0] if user and user["portal"] == "user" else 0
        return {"unread_count": count}

    @app.get("/pages/index.html")
    @app.get("/")
    def home():
        return render_template("index.html")

    @app.get("/pages/dashboard.html")
    @security.login_required
    def dashboard():
        user_id = g.user["id"]
        recent = db().execute(
            "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 4", (user_id,),
        ).fetchall()
        exchange_count = db().execute(
            "SELECT COUNT(*) FROM proposals WHERE recipient_id = ? AND status = 'PENDING'", (user_id,),
        ).fetchone()[0]
        tour_pending = db().execute("SELECT 1 FROM pending_tours WHERE user_id = ?", (user_id,)).fetchone()
        return render_template("dashboard.html", recent=recent, exchange_count=exchange_count, tour_pending=tour_pending,
                               library=resources.catalogue(user_id))

    @app.get("/assets/<path:filename>")
    def assets(filename):
        return send_from_directory(ROOT / "assets", filename)

    @app.get("/css/<path:filename>")
    def css(filename):
        return send_from_directory(ROOT / "css", filename)

    @app.get("/js/<path:filename>")
    def js(filename):
        return send_from_directory(ROOT / "js", filename)

    @app.errorhandler(HTTPException)
    def http_error(error):
        response = error.get_response()
        response.set_data(render_template("error.html", error=error))
        return response

    @app.after_request
    def security_headers(response):
        map_page = request.endpoint == "places.index"
        tiles = " data: https://tile.openstreetmap.org" if map_page else ""
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
            f"form-action 'self'; object-src 'none'; img-src 'self' blob:{tiles}; media-src 'self' blob:; "
            "script-src 'self'; style-src 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "strict-origin" if map_page else "no-referrer"
        if request.endpoint not in {"css", "js", "assets"}:
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.cli.command("init-db")
    def init_db_command():
        click.echo("EPIHUB SQLite database is ready.")

    return app
