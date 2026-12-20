"""Run the dashboard on loopback and only wallet confirmations on private Wi-Fi."""
import argparse
import ipaddress
import threading

from flask import Flask, send_from_directory
from werkzeug.serving import WSGIRequestHandler, make_server

from . import ROOT, create_app, i18n, payments, security
from .db import close_db


class PaymentHandler(WSGIRequestHandler):
    def log_request(self, code="-", size="-"):
        # Payment links are private. Keep them out of access logs.
        if "/pay/" not in self.path and "/wallet/payments/" not in self.path:
            super().log_request(code, size)


def phone_app(database, address):
    app = Flask(__name__, static_folder=None, template_folder=str(ROOT / "pages"))
    app.config.update(DATABASE=database, TRUSTED_HOSTS=[address], SECURE_COOKIES=False,
                      MAX_CONTENT_LENGTH=4096)
    app.teardown_appcontext(close_db)
    i18n.install(app)
    app.before_request(security.load_session)
    app.before_request(security.protect_post)
    app.after_request(security.apply_session_cookie)
    app.add_template_global(security.csrf_token, "csrf_token")
    app.register_blueprint(payments.phone)

    @app.get("/css/style.css")
    def css():
        return send_from_directory(ROOT / "css", "style.css")

    @app.get("/assets/fonts/<any('inter.woff2','montserrat.woff2'):filename>")
    def fonts(filename):
        return send_from_directory(ROOT / "assets" / "fonts", filename)

    @app.after_request
    def headers(response):
        response.headers["Cache-Control"] = "no-store"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'none'; script-src 'none'"
        )
        return response

    return app


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--phone-ip", required=True, type=ipaddress.IPv4Address)
    ip = parser.parse_args().phone_ip
    if not any(ip in ipaddress.ip_network(net) for net in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
        parser.error("Choose the computer's private Wi-Fi address.")
    app = create_app(dict(SECURE_COOKIES=False, PHONE_ORIGIN=f"http://{ip}:5056"))
    with make_server(str(ip), 5056, phone_app(app.config["DATABASE"], str(ip)),
                     threaded=True, request_handler=PaymentHandler) as mobile:
        with make_server("127.0.0.1", 5000, app, threaded=True, request_handler=PaymentHandler) as desktop:
            threading.Thread(target=mobile.serve_forever, daemon=True).start()
            print(f"Dashboard http://127.0.0.1:5000 | Wallet confirmation http://{ip}:5056", flush=True)
            try:
                desktop.serve_forever()
            finally:
                mobile.shutdown()
