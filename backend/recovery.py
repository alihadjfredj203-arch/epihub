"""Session-bound recovery challenges and Brevo delivery."""
import hmac
import json
import os
import secrets
import time
from urllib.request import HTTPRedirectHandler, Request, build_opener

from flask import current_app, g, render_template, request

from .db import db, write_transaction
from .security import digest, issue_session, reserve_attempt, revoke_user_sessions


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None  # Never forward the API key to a redirect target.


def configured():
    return (len(os.environ.get("EPIHUB_RESET_SECRET", "")) >= 32
            and bool(os.environ.get("BREVO_API_KEY")) and bool(os.environ.get("EPIHUB_MAIL_FROM")))


def deliver(payload, logger):
    try:
        req = Request("https://api.brevo.com/v3/smtp/email", data=json.dumps(payload).encode(),
                      headers={"api-key": os.environ["BREVO_API_KEY"], "Content-Type": "application/json"})
        with build_opener(NoRedirect()).open(req, timeout=8) as response:
            if response.status != 201:
                logger.warning("Unexpected Brevo response status %s", response.status)
    except (OSError, ValueError, KeyError) as error:
        logger.error("Recovery delivery failed (%s)", getattr(error, "code", type(error).__name__))


def mac(session, code):
    return hmac.digest(os.environ["EPIHUB_RESET_SECRET"].encode(),
                       f"{session}:{code}".encode(), "sha256").hex()


def current(connection=None):
    if not g.session:
        return None
    return (connection or db()).execute(
        "SELECT * FROM password_resets WHERE session_hash = ?", (g.session["token_hash"],)
    ).fetchone()


def send(email, response):
    session = g.session["token_hash"]
    code = f"{secrets.randbelow(1_000_000):06d}"
    with write_transaction() as connection:
        now = int(time.time())
        if not connection.execute(
            "SELECT 1 FROM sessions WHERE token_hash = ? AND user_id IS NULL AND expires_at > ?",
            (session, now),
        ).fetchone():
            return
        prior = current(connection)
        key = digest(email)
        wait = reserve_attempt(connection, now, [
            (f"reset-ip:{request.remote_addr}", 20, 3600),
            (f"reset-cooldown:{key}", 1, 60),
            (f"reset-send:{key}", 4, 3600),
        ])
        if wait and prior and prior["email"] == email and not prior["verified_until"]:
            connection.execute("UPDATE password_resets SET resend_at = ? WHERE session_hash = ?",
                               (now + wait, session))
            return
        user = connection.execute(
            "SELECT id FROM users WHERE email = ? AND status = 'ACTIVE'", (email,)
        ).fetchone()
        uid = user["id"] if user and not wait else None
        if uid:
            connection.execute(
                "UPDATE password_resets SET code_mac = NULL WHERE user_id = ? AND verified_until IS NULL",
                (uid,),
            )
        connection.execute("DELETE FROM password_resets WHERE session_hash = ?", (session,))
        connection.execute(
            """INSERT INTO password_resets(session_hash,email,user_id,code_mac,resend_at,expires_at)
               VALUES (?,?,?,?,?,?)""", (session, email, uid, mac(session, code), now + (wait or 60), now + 600),
        )
        connection.execute("UPDATE sessions SET expires_at = ? WHERE token_hash = ?", (now + 1800, session))

    if uid:
        payload = {
            "sender": {"name": "EPIHUB", "email": os.environ["EPIHUB_MAIL_FROM"]},
            "to": [{"email": email}], "subject": "Reset your EPIHUB password",
            "htmlContent": render_template("reset_email.html", code=code),
            "textContent": f"Your EPIHUB password reset code is {code}. It expires in 10 minutes. "
                           "Never share this code. If you did not request it, ignore this message.",
        }
        logger = current_app.logger
        # Finish the generic HTTP response before waiting for the provider.
        response.call_on_close(lambda: deliver(payload, logger))


def verify(code):
    with write_transaction() as connection:
        row = current(connection)
        now = int(time.time())
        if not row or not row["code_mac"] or row["expires_at"] <= now or row["attempts"] >= 5:
            return False
        if reserve_attempt(connection, now, [
            (f"verify-ip:{request.remote_addr}", 40, 900),
            (f"verify-email:{digest(row['email'])}", 10, 900),
        ]):
            return False
        session = row["session_hash"]
        if not hmac.compare_digest(row["code_mac"], mac(session, code)) or not row["user_id"]:
            connection.execute("UPDATE password_resets SET attempts = attempts + 1 WHERE session_hash = ?",
                               (session,))
            return False
        # Rotate both the anonymous cookie and CSRF token. Deleting the old
        # session consumes the challenge through the foreign key.
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (session,))
        g.new_session = issue_session(connection)
        until = now + 300
        connection.execute(
            """INSERT INTO password_resets(session_hash,email,user_id,resend_at,expires_at,verified_until)
               VALUES (?,?,?,?,?,?)""",
            (digest(g.new_session[0]), row["email"], row["user_id"], now, until, until),
        )
        return True


def authorized(row):
    return row and row["verified_until"] and row["verified_until"] > time.time()


def reset(encoded):
    with write_transaction() as connection:
        row = current(connection)
        if not authorized(row):
            return False
        # The users trigger consumes all outstanding grants in this transaction.
        changed = connection.execute(
            """UPDATE users SET password_hash = ?, updated_at = CURRENT_TIMESTAMP
               WHERE id = ? AND email = ? AND status = 'ACTIVE'""",
            (encoded, row["user_id"], row["email"]),
        )
        if changed.rowcount != 1:
            return False
        revoke_user_sessions(connection, row["user_id"])
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (row["session_hash"],))
        g.clear_session = True
        return True
