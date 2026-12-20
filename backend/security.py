import base64
import hashlib
import hmac
import secrets
import time
from functools import lru_cache, wraps

from flask import abort, current_app, g, redirect, request, url_for

from .db import db, write_transaction

COOKIE_NAME = "campushub_session"
SESSION_SECONDS = 8 * 60 * 60
FORM_SECONDS = 30 * 60
LOGIN_WINDOW = 15 * 60


def digest(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def load_session():
    g.session = None
    g.user = None
    token = request.cookies.get(COOKIE_NAME, "")
    if len(token) != 43 or not token.isascii():
        return
    g.session = db().execute(
        "SELECT * FROM sessions WHERE token_hash = ? AND expires_at > ?",
        (digest(token), int(time.time())),
    ).fetchone()
    if g.session is not None and g.session["user_id"] is not None:
        g.user = active_session_user(db())
        if g.user is None:
            g.session = None


def allowed_owner(connection, user):
    if user is None or user["role"] != "SUPER_ADMIN":
        return user
    # Older installations could have several super admins. Never pick one arbitrarily.
    owner = current_app.config.get("SUPER_ADMIN_ID")
    if owner is None:
        rows = connection.execute(
            "SELECT id FROM users WHERE role = 'SUPER_ADMIN' AND status = 'ACTIVE' LIMIT 2"
        ).fetchall()
        if len(rows) != 1:
            return None
        owner = rows[0]["id"]
    return user if str(owner) == str(user["id"]) else None


def active_session_user(connection):
    user = connection.execute(
        """SELECT users.id, first_name, last_name, email, role, status, created_at,
                  updated_at, last_login, c.portal,
                  (SELECT token FROM profile_photos WHERE user_id=users.id) AS photo_token
           FROM users JOIN sessions ON sessions.user_id = users.id
           JOIN login_context c ON c.token_hash = sessions.token_hash AND c.login_role = users.role
           LEFT JOIN login_access a ON a.user_id = users.id
           WHERE sessions.token_hash = ? AND sessions.expires_at > ? AND status = 'ACTIVE'
             AND (c.portal = 'user' OR role IN ('ADMIN','SUPER_ADMIN'))
             AND (role = 'SUPER_ADMIN' OR (role = 'USER' AND a.user_id IS NOT NULL)
                  OR (role = 'ADMIN' AND a.id_hash IS NOT NULL))""",
        (g.session["token_hash"], int(time.time())),
    ).fetchone()
    return allowed_owner(connection, user)


def isolate_admin_portal():
    if not g.user or g.user["portal"] != "admin" or request.endpoint is None:
        return
    if request.blueprint in {"users", "admin_chat", "moderation"} or request.endpoint in {"auth.logout", "assets", "css", "js"}:
        return
    if request.method in {"GET", "HEAD"}:
        return redirect(url_for("users.center"))
    abort(403)


def require_current_user(connection, role=None):
    # Recheck inside the write transaction in case another request revoked access.
    user = active_session_user(connection)
    if user is None or (role is not None and user["role"] != role):
        abort(403)
    return user


def issue_session(connection, user_id=None):
    token = secrets.token_urlsafe(32)
    csrf = secrets.token_urlsafe(32)
    lifetime = FORM_SECONDS if user_id is None else SESSION_SECONDS
    now = int(time.time())
    connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    connection.execute(
        "INSERT INTO sessions VALUES (?, ?, ?, ?)",
        (digest(token), csrf, user_id, now + lifetime),
    )
    return token, csrf, lifetime


@lru_cache(maxsize=1)
def profile_encryption():
    # Full ID display is optional. Login and ID verification never depend on it.
    try:
        from cryptography import fernet
    except (ImportError, OSError, RuntimeError):
        current_app.logger.warning("Profile encryption unavailable. Student IDs will stay masked.", exc_info=True)
        return None
    return fernet


def profile_cipher(fernet, token):
    # Only the browser holds the random session secret. SQLite stores its digest.
    key = hmac.digest(token.encode("ascii"), b"epihub/profile/student-id/v1", "sha256")
    return fernet.Fernet(base64.urlsafe_b64encode(key))


def start_login(connection, user, portal, verified_id=None):
    g.new_session = issue_session(connection, user["id"])
    token = g.new_session[0]
    connection.execute(
        "INSERT INTO login_context(token_hash, portal, login_role) VALUES (?, ?, ?)",
        (digest(token), portal, user["role"]),
    )
    if verified_id and (fernet := profile_encryption()):
        encrypted = profile_cipher(fernet, token).encrypt(verified_id.encode("ascii"))
        connection.execute("INSERT INTO profile_student_ids VALUES (?, ?)", (digest(token), encrypted))


def profile_student_id():
    row = db().execute("SELECT encrypted_id FROM profile_student_ids WHERE token_hash = ?",
                       (g.session["token_hash"],)).fetchone()
    if row and (fernet := profile_encryption()):
        try:
            return profile_cipher(fernet, request.cookies[COOKIE_NAME]).decrypt(row[0]).decode("ascii")
        except fernet.InvalidToken:
            return None


def csrf_token():
    if g.session is not None:
        return g.session["csrf_token"]
    if "new_session" not in g:
        with write_transaction() as connection:
            g.new_session = issue_session(connection)
    return g.new_session[1]


def protect_post():
    if request.method == "POST":
        supplied = request.form.get("csrf_token", "")
        if (g.session is None or len(supplied) != 43 or not supplied.isascii()
                or not secrets.compare_digest(supplied, g.session["csrf_token"])):
            abort(403, "Your form session expired or was invalid. Reopen the form and try again.")


def apply_session_cookie(response):
    if "new_session" in g:
        token, _, lifetime = g.new_session
        response.set_cookie(
            COOKIE_NAME, token, max_age=lifetime, httponly=True, samesite="Lax",
            secure=current_app.config["SECURE_COOKIES"],
        )
    elif g.get("clear_session"):
        response.delete_cookie(
            COOKIE_NAME, httponly=True, samesite="Lax",
            secure=current_app.config["SECURE_COOKIES"],
        )
    return response


def revoke_user_sessions(connection, user_id):
    connection.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
    if g.user and g.user["id"] == user_id:
        g.clear_session = True


def reserve_login_attempt(email):
    now = int(time.time())
    buckets = [(f"ip:{request.remote_addr}", 50)]
    if email is not None:
        buckets.append((f"account:{digest(email)}", 8))
    with write_transaction() as connection:
        return reserve_attempt(connection, now, [(key, limit, LOGIN_WINDOW) for key, limit in buckets])


def reserve_attempt(connection, now, buckets):
    connection.execute("DELETE FROM login_limits WHERE expires_at <= ?", (now,))
    for key, limit, window in buckets:
        row = connection.execute(
            "SELECT attempts, expires_at FROM login_limits WHERE bucket = ?", (key,),
        ).fetchone()
        if row is not None and row["attempts"] >= limit:
            return row["expires_at"] - now
    connection.executemany(
        """INSERT INTO login_limits (bucket, attempts, expires_at) VALUES (?, 1, ?)
           ON CONFLICT(bucket) DO UPDATE SET attempts = attempts + 1""",
        [(key, now + window) for key, _, window in buckets],
    )
    return 0


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            if request.method in {"GET", "HEAD"}:
                return redirect(url_for("auth.login"))
            abort(401)
        return view(*args, **kwargs)

    return wrapped


def roles_required(*roles):
    def decorate(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["portal"] != "admin" or g.user["role"] not in roles:
                abort(403)
            return view(*args, **kwargs)

        return wrapped
    return decorate
