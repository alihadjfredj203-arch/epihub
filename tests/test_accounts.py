import re
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import create_app
from backend.db import db, init_db
from backend.security import COOKIE_NAME

PASSWORD = "Long test passphrase 42!"
NEW_PASSWORD = "A second test passphrase!"
STUDENT = "student@example.com"
OWNER = "owner@example.com"
DASHBOARD = "/pages/dashboard.html"


class AccountTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = create_app({
            "DATABASE": Path(directory.name) / "test.sqlite3",
            "TESTING": True,
        })
        self.client = self.app.test_client()

    def token(self, page, client=None):
        response = (client or self.client).get(page)
        self.assertEqual(response.status_code, 200)
        return re.search(rb'name="csrf_token" value="([^"]+)"', response.data)[1].decode()

    def post(self, page, token, client=None, **fields):
        return (client or self.client).post(page, data={"csrf_token": token, **fields})

    def register(self, email=STUDENT, approved=True, **fields):
        result = self.post("/register", self.token("/register"), **{
            "email": email, "first_name": "Sam", "last_name": "River",
            "phone_number": "+33 123456789", "password": PASSWORD, **fields,
        })

        if approved and result.status_code == 303:
            with self.app.app_context(), db() as connection:
                connection.execute("INSERT INTO login_access(user_id) SELECT id FROM users WHERE email = ?", (email,))
        return result

    def login(self, email=STUDENT, client=None, password=PASSWORD, portal="user", mode="none", student_id=""):
        return self.post("/login", self.token("/login", client), client, email=email, password=password,
                         portal=portal, id_mode=mode, student_id=student_id)

    def row(self, email=STUDENT):
        with self.app.app_context():
            return db().execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

    def bootstrap(self):
        with patch("backend.bootstrap.getpass.getpass", side_effect=[PASSWORD, PASSWORD]):
            result = self.app.test_cli_runner().invoke(
                args=["init-super-admin"], input=f"Campus\nOwner\n{OWNER}\n",
            )
        self.assertEqual(result.exit_code, 0, result.output)

    def test_registration_login_logout_and_protected_routes(self):
        for page in (DASHBOARD, "/pages/marketplace.html", "/profile", "/users"):
            self.assertEqual(self.client.get(page).location, "/login")
        self.assertEqual(self.client.post("/register").status_code, 403)
        self.assertEqual(self.register("not-an-email").status_code, 400)
        self.assertEqual(self.register(password="short").status_code, 400)
        self.assertEqual(self.register(role="SUPER_ADMIN", status="DISABLED").status_code, 303)
        self.assertEqual(self.register(STUDENT.upper()).status_code, 409)
        user = self.row()
        self.assertEqual((user["role"], user["status"]), ("USER", "ACTIVE"))
        self.assertTrue(user["password_hash"].startswith("$argon2id$"))
        self.assertIsNone(user["last_login"])

        old_cookie = self.client.get_cookie(COOKIE_NAME).value
        response = self.login()
        self.assertEqual(response.status_code, 303)
        cookie = response.headers["Set-Cookie"]
        for attribute in ("HttpOnly", "Secure", "SameSite=Lax"):
            self.assertIn(attribute, cookie)
        new_cookie = self.client.get_cookie(COOKIE_NAME).value
        self.assertNotEqual(old_cookie, new_cookie)
        self.assertIsNotNone(self.row()["last_login"])
        dashboard = self.client.get(DASHBOARD)
        self.assertIn(b"Sam River", dashboard.data)
        self.assertNotIn(b"123456789", dashboard.data)
        self.assertEqual(self.client.get("/admin").status_code, 403)
        self.assertEqual(dashboard.headers["Cache-Control"], "no-store")
        self.assertEqual(self.client.get("/pages/marketplace.html").status_code, 200)
        self.assertEqual(self.client.get("/users").status_code, 403)
        self.assertEqual(self.client.get("/logout").status_code, 405)
        self.assertEqual(self.client.post("/logout").status_code, 403)
        self.assertEqual(self.post("/logout", self.token(DASHBOARD)).status_code, 303)
        self.client.set_cookie(COOKIE_NAME, new_cookie)
        self.assertEqual(self.client.get(DASHBOARD).location, "/login")

    def test_expired_phone_login_retries_without_disconnecting_pc(self):
        self.register()
        self.assertEqual(self.login().location, DASHBOARD)
        phone = self.app.test_client()
        stale = self.token("/login", phone)
        with self.app.app_context(), db() as connection:
            connection.execute("UPDATE sessions SET expires_at = 0 WHERE user_id IS NULL")
        retry = self.post("/login", stale, phone, email=STUDENT, password=PASSWORD)
        self.assertEqual(retry.status_code, 303)
        self.assertEqual(retry.location, "/login?retry=1")
        self.assertEqual(phone.get(DASHBOARD).location, "/login")
        page = phone.get(retry.location)
        self.assertIn(b"allow cookies", page.data)
        self.assertNotIn(PASSWORD.encode(), page.data)
        fresh = re.search(rb'name="csrf_token" value="([^"]+)"', page.data)[1].decode()
        self.assertNotEqual(stale, fresh)
        self.assertEqual(self.post("/login", fresh, phone, email=STUDENT, password=PASSWORD, portal="user", id_mode="none").location,
                         DASHBOARD)
        for device in (self.client, phone):
            self.assertEqual(device.get(DASHBOARD).status_code, 200)
        self.post("/logout", self.token("/profile", phone), phone)
        self.assertEqual(phone.get(DASHBOARD).location, "/login")
        self.assertEqual(self.client.get(DASHBOARD).status_code, 200)

    def test_login_without_cookie_or_with_wrong_token_cannot_authenticate(self):
        self.register()
        token = self.token("/login")
        phone = self.app.test_client()
        for _ in range(2):
            response = self.post("/login", token, phone, email=STUDENT, password=PASSWORD)
            self.assertEqual(response.location, "/login?retry=1")
            self.assertEqual(phone.get(DASHBOARD).location, "/login")
            phone.get(response.location)
        self.assertIsNone(self.row()["last_login"])

    def test_profile_edit_escapes_names_and_password_change_revokes_sessions(self):
        self.assertEqual(self.register().status_code, 303)
        self.assertEqual(self.login().status_code, 303)
        other = self.app.test_client()
        self.assertEqual(self.login(client=other).status_code, 303)
        token = self.token("/profile")
        fields = dict(first_name="<b>Sam</b>", last_name="River", email=STUDENT,
                      phone_number="+33 123456789", role="SUPER_ADMIN", status="DISABLED")
        self.assertEqual(self.post("/profile", token, **{**fields, "email": OWNER}).status_code, 400)
        self.assertEqual(self.post("/profile", token, **fields).status_code, 303)
        self.assertEqual((self.row()["role"], self.row()["status"]), ("USER", "ACTIVE"))
        self.assertIn(b"&lt;b&gt;Sam&lt;/b&gt;", self.client.get(DASHBOARD).data)
        self.assertEqual(self.post("/profile/password", token, current_password="wrong",
                                   password=NEW_PASSWORD).status_code, 400)
        self.assertEqual(self.post("/profile/password", token, current_password=PASSWORD,
                                   password=NEW_PASSWORD).status_code, 303)
        self.assertEqual(other.get(DASHBOARD).location, "/login")
        self.assertEqual(self.login(password=PASSWORD).status_code, 401)
        self.assertEqual(self.login(password=NEW_PASSWORD).status_code, 303)

    def test_super_admin_controls_status_and_roles(self):
        self.assertEqual(self.register().status_code, 303)
        self.bootstrap()
        self.assertNotEqual(self.app.test_cli_runner().invoke(args=["init-super-admin"]).exit_code, 0)
        self.assertEqual(self.login().status_code, 303)
        target = f"/users/{self.row()['id']}"
        owner = f"/users/{self.row(OWNER)['id']}"
        self.assertEqual(self.post(target, self.token("/profile"), role="ADMIN",
                                   status="ACTIVE").status_code, 403)
        admin = self.app.test_client()
        self.assertEqual(self.login(OWNER, admin, portal="admin").status_code, 303)
        token = self.token(owner, admin)
        self.assertEqual(self.post(owner, token, admin, role="USER", status="ACTIVE").status_code, 409)
        self.assertEqual(self.post(owner, token, admin, role="SUPER_ADMIN", status="DISABLED").status_code, 409)
        self.assertEqual(self.post(target, token, admin, role="MODERATOR", status="ACTIVE").status_code, 400)
        for page in ("/users", target):
            response = admin.get(page)
            self.assertEqual(response.status_code, 200)
            self.assertIn(STUDENT.encode(), response.data)
            self.assertNotIn(b"123456789", response.data)
            self.assertNotIn(b"$argon2", response.data)
        self.assertEqual(self.post(target, token, admin, role="SUPER_ADMIN", status="ACTIVE").status_code, 403)
        self.assertEqual(self.post(target, token, admin, role="ADMIN", status="ACTIVE").status_code, 403)
        self.assertEqual(self.post("/users/admins", token, admin, name="Sam River", email=STUDENT,
                                   student_id="CAMPUS123").status_code, 303)
        self.assertEqual(self.client.get(DASHBOARD).location, "/login")
        self.assertEqual(self.post(target, token, admin, role="ADMIN", status="DISABLED").status_code, 303)
        self.assertEqual(self.login(mode="id", student_id="CAMPUS123").status_code, 401)
        self.assertEqual(self.post(target, token, admin, role="ADMIN", status="ACTIVE").status_code, 303)
        self.assertEqual(self.login(mode="id", student_id="CAMPUS123").status_code, 303)
        self.assertEqual(self.client.get("/users").status_code, 403)
        self.assertNotIn(b"Manage users", self.client.get(DASHBOARD).data)
        self.assertEqual(self.post(target, self.token("/profile"), role="SUPER_ADMIN",
                                   status="ACTIVE").status_code, 403)

    def test_admin_login_requires_appointment_even_without_id_prompt(self):
        self.register(approved=False)
        with self.app.app_context(), db() as conn:
            conn.execute("UPDATE users SET role = 'ADMIN' WHERE email = ?", (STUDENT,))
        self.assertEqual(self.post("/login", self.token("/login"), portal="admin",
                                   email=STUDENT, password=PASSWORD).status_code, 401)

    def test_access_approval_and_delegation(self):
        self.bootstrap()
        self.register(approved=False)
        self.register("other@example.org", approved=False)
        target = f"/users/{self.row()['id']}"
        other = f"/users/{self.row('other@example.org')['id']}"
        self.assertIn(b"Access pending", self.login().data)
        self.assertEqual(self.login(portal="admin").status_code, 401)
        owner = self.app.test_client()
        self.assertEqual(self.post("/login", self.token("/login", owner), owner, portal="admin",
                                   email=OWNER, password=PASSWORD).location, "/admin")
        center = owner.get("/admin").data
        self.assertIn(b"Pending approvals", center)
        self.assertIn(b"Approve without ID", center)
        self.assertNotIn(b"Campus wallet", center)
        self.assertNotIn(b"Academic library", owner.get("/profile").data)
        for path in (DASHBOARD, "/resources", "/notifications", "/pages/marketplace.html"):
            self.assertEqual(owner.get(path).location, "/admin")
        token = self.token("/users", owner)
        self.assertEqual(self.post("/resources", token, owner).status_code, 403)
        self.assertEqual(self.post("/users/admins", token, owner, email=STUDENT,
                                   name="Wrong name", student_id="ST1234").status_code, 400)
        self.assertEqual(self.post("/users/admins", token, owner, email=STUDENT,
                                   name="Sam River", student_id="ST1234").status_code, 303)
        self.assertEqual(self.login(portal="admin", password="wrong").status_code, 401)
        self.assertEqual(self.post("/login", self.token("/login"), portal="admin",
                                   email=STUDENT, password=PASSWORD).location, "/admin")
        page = self.client.get("/users").data
        self.assertIn(b"XXX234", page)
        self.assertNotIn(b"ST1234", page)
        self.assertNotIn(b"Add admin", page)
        permission = target + "/no-id-permission"
        self.assertIn(b"Allow No ID approvals", owner.get("/users?view=admins").data)
        self.assertNotIn(b"Approve without ID", page)
        self.assertNotIn(b'value="none"', self.client.get(other).data)
        key = self.token(other)
        self.assertEqual(self.post(permission, key, allow="1").status_code, 403)
        self.assertEqual(self.post(other + "/access", key, id_mode="none").status_code, 403)
        self.assertEqual(self.post(other + "/no-id-permission", token, owner, allow="1").status_code, 403)
        self.assertEqual(self.post("/users/admins", key).status_code, 403)
        self.assertEqual(self.post(other, key, role="ADMIN", status="ACTIVE").status_code, 403)
        self.assertEqual(self.post(target + "/access", key, id_mode="none").status_code, 403)
        self.assertEqual(self.post(other + "/access", key, id_mode="id", student_id="A12").status_code, 400)
        self.assertEqual(self.post(other + "/access", key, id_mode="id", student_id="A12345").status_code, 303)
        student = self.app.test_client()
        def sign_in(**kwargs):
            return self.login("other@example.org", student, **kwargs)
        self.assertEqual(sign_in().status_code, 401)
        self.assertEqual(sign_in(mode="id").status_code, 401)
        self.assertEqual(sign_in(mode="id", student_id="ST1234").status_code, 401)
        self.assertEqual(sign_in(mode="id", student_id="A12345").location, DASHBOARD)
        self.assertNotIn(b"XXX345", student.get(DASHBOARD).data)
        self.assertEqual(self.post(permission, token, owner, allow="1").status_code, 303)
        self.assertIn(b"Approve without ID", self.client.get("/users").data)
        self.assertEqual(self.post(other + "/access", key, id_mode="none").status_code, 303)
        self.assertEqual(self.post(permission, token, owner, allow="0").status_code, 303)
        self.assertEqual(self.post(other + "/access", key, id_mode="none").status_code, 403)
        self.assertEqual(student.get(DASHBOARD).location, "/login")
        self.assertEqual(sign_in(mode="id", student_id="A12345").status_code, 401)
        self.assertEqual(sign_in().location, DASHBOARD)
        self.assertEqual(self.post(other + "/access", key, id_mode="pending").status_code, 303)
        self.assertEqual(student.get(DASHBOARD).location, "/login")
        self.assertEqual(sign_in().status_code, 401)
        self.assertEqual(self.post(target, token, owner, role="USER", status="ACTIVE").status_code, 303)
        self.assertEqual(self.client.get("/users").location, "/login")

    def test_legacy_sessions_and_existing_owner_setup(self):
        self.register(approved=False)
        with self.app.app_context():
            with db() as conn:
                conn.execute("INSERT INTO sessions VALUES (?, ?, ?, ?)", ("old", "token", self.row()["id"], 4102444800))
            init_db()
            self.assertIsNone(db().execute("SELECT 1 FROM sessions WHERE token_hash='old'").fetchone())
        self.assertEqual(self.login(portal="admin").status_code, 401)
        for password, expected in [("wrong", 1), (PASSWORD, 0)]:
            with patch("backend.bootstrap.getpass.getpass", return_value=password):
                result = self.app.test_cli_runner().invoke(
                    args=["init-super-admin", "--existing"], input=STUDENT + "\n",
                )
            self.assertEqual(result.exit_code, expected, result.output)
        self.assertEqual(self.login(portal="admin").location, "/admin")
        with self.app.app_context():
            init_db()
        self.assertEqual(self.client.get("/users").status_code, 200)
        with self.app.app_context(), db() as conn:
            conn.execute("INSERT INTO users(first_name,last_name,email,password_hash,role) "
                         "SELECT first_name,last_name,?,password_hash,role FROM users WHERE email=?", (OWNER, STUDENT))
        self.assertEqual(self.client.get("/users").location, "/login")
        self.app.config["SUPER_ADMIN_ID"] = str(self.row()["id"])
        self.assertEqual(self.client.get("/users").status_code, 200)
        self.assertEqual(self.login(OWNER, self.app.test_client(), portal="admin").status_code, 401)

    def test_login_limit_persists_across_browser_sessions(self):
        self.assertEqual(self.register().status_code, 303)
        for _ in range(8):
            self.assertEqual(self.login(password="wrong").status_code, 401)
        response = self.login(client=self.app.test_client())
        self.assertEqual(response.status_code, 429)
        self.assertGreater(int(response.headers["Retry-After"]), 0)

    def test_csrf_session_binding_and_expiration(self):
        token = self.token("/register")
        other = self.app.test_client()
        self.token("/register", other)
        self.assertEqual(self.post("/register", token, other).status_code, 403)
        self.assertEqual(self.register().status_code, 303)
        self.assertEqual(self.login().status_code, 303)
        with self.app.app_context(), db() as connection:
            connection.execute("UPDATE sessions SET expires_at = 0 WHERE user_id IS NOT NULL")
        self.assertEqual(self.client.get(DASHBOARD).location, "/login")

    def test_email_change_requires_password_and_revokes_sessions(self):
        self.assertEqual(self.register().status_code, 303)
        self.assertEqual(self.login().status_code, 303)
        other = self.app.test_client()
        self.assertEqual(self.login(client=other).status_code, 303)
        token = self.token("/profile")
        fields = dict(first_name="Sam", last_name="River", email=OWNER)
        self.assertEqual(self.post("/profile", token, **fields).status_code, 400)
        self.assertEqual(self.post("/profile", token, current_password=PASSWORD,
                                   **fields).location, "/login")
        self.assertEqual(other.get(DASHBOARD).location, "/login")
        self.assertIsNone(self.row())
        self.assertEqual(self.login(OWNER).status_code, 303)

    def test_previous_email_only_available_to_original_owner(self):
        self.register()
        self.register(OWNER)
        self.login()
        replacement = "replacement@example.org"

        def change(email):
            return self.post("/profile", self.token("/profile"), first_name="Sam", last_name="River",
                             current_password=PASSWORD, email=email)

        self.assertEqual(change(replacement).status_code, 303)
        self.assertEqual(self.register("  " + STUDENT.upper() + " ").status_code, 409)
        self.assertEqual(self.login(STUDENT).status_code, 401)
        self.assertEqual(self.login(OWNER).status_code, 303)
        self.assertEqual(change(STUDENT.upper()).status_code, 409)
        self.assertIsNotNone(self.row(OWNER))
        self.post("/logout", self.token("/profile"))
        self.assertEqual(self.login(replacement).status_code, 303)
        self.assertEqual(change(STUDENT).status_code, 303)
        self.assertEqual(self.register(replacement).status_code, 409)
        self.assertEqual(self.login(STUDENT).status_code, 303)

    def test_upgrade_and_deletion_keep_email_reserved_after_id_reuse(self):
        self.register()
        original = self.row()
        with self.app.app_context():
            # Simulate an installation from before reservations existed.
            db().executescript("""
                DROP TRIGGER reserve_registration_email;
                DROP TRIGGER reserve_profile_email;
                DROP TABLE email_reservations;
            """)
            init_db()
            init_db()
            self.assertEqual(dict(db().execute("SELECT * FROM users").fetchone()), dict(original))
            with db() as conn:
                conn.execute("UPDATE users SET email = ? WHERE id = ?", (OWNER, original["id"]))
                conn.execute("DELETE FROM users WHERE id = ?", (original["id"],))
            init_db()
            self.assertEqual(db().execute(
                "SELECT COUNT(*) FROM email_reservations WHERE owner_id IS NULL"
            ).fetchone()[0], 2)
        self.assertEqual(self.register(STUDENT).status_code, 409)
        self.assertEqual(self.register(OWNER).status_code, 409)
        self.assertEqual(self.register("fresh@example.org").status_code, 303)
        self.assertEqual(self.row("fresh@example.org")["id"], original["id"])
        with self.app.app_context(), self.assertRaises(sqlite3.IntegrityError), db() as conn:
            conn.execute("UPDATE users SET email = ?", (STUDENT,))

    def test_sqlite_constraints(self):
        self.assertEqual(self.register().status_code, 303)
        with self.app.app_context():
            for column, invalid in (("role", "MODERATOR"), ("status", "UNKNOWN"), ("password_hash", "plaintext")):
                with self.assertRaises(sqlite3.IntegrityError), db():
                    db().execute(f"UPDATE users SET {column} = ?", (invalid,))


if __name__ == "__main__":
    unittest.main()
