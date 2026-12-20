import json
from pathlib import Path
from urllib.parse import urlencode

from flask import request


FRENCH = json.loads(Path(__file__).with_name("fr.json").read_text(encoding="utf-8"))


def language():
    choice = request.args.get("lang")
    if choice in ("en", "fr"):
        return choice
    return "fr" if request.cookies.get("epihub_lang") == "fr" else "en"


def translate(message):
    return FRENCH.get(message, message) if language() == "fr" else message


def language_link(code):
    args = [(key, value) for key, value in request.args.items(multi=True) if key != "lang"]
    return "?" + urlencode([*args, ("lang", code)])


def install(app):
    app.jinja_env.globals.update(tr=translate, language=language, language_link=language_link, french=FRENCH)

    @app.after_request
    def remember_language(response):
        if request.args.get("lang") in ("en", "fr") and response.mimetype == "text/html":
            response.set_cookie("epihub_lang", language(), max_age=31536000,
                                secure=request.is_secure, httponly=True, samesite="Lax")
        return response
