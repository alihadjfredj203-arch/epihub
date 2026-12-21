import re
import sqlite3
import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from PIL import Image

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
            "phone_number": "+33 123456789", "password": PASSWORD,
            "confirmation": fields.get("password", PASSWORD), **fields,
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

    def revision(self, client, path):
        return re.search(rb'name="revision" value="(\d+)"', client.get(path).data)[1].decode()

    def bootstrap(self):
        with patch("backend.bootstrap.getpass.getpass", side_effect=[PASSWORD, PASSWORD]):
            result = self.app.test_cli_runner().invoke(
                args=["init-super-admin"], input=f"Campus\nOwner\n{OWNER}\n",
            )
        self.assertEqual(result.exit_code, 0, result.output)

    def test_registration_confirmation(self):
        self.assertIn(b'name="confirmation"', self.client.get("/register").data)
        for confirmation in (None, "", NEW_PASSWORD):
            response = self.register(confirmation=confirmation)
            self.assertEqual(response.status_code, 400)
            self.assertIn(b"Passwords did not match.", response.data)
            self.assertNotIn(PASSWORD.encode(), response.data)
            self.assertIsNone(self.row())

    def test_first_login_tour(self):
        self.register()
        self.login()
        self.assertIn(b"data-tour-pending", self.client.get(DASHBOARD).data)
        self.assertEqual(self.client.post("/tour/dismiss").status_code, 403)
        self.assertEqual(self.post("/tour/dismiss", self.token(DASHBOARD)).status_code, 204)
        self.post("/logout", self.token(DASHBOARD))
        self.login()
        dashboard = self.client.get(DASHBOARD).data
        self.assertNotIn(b"data-tour-pending", dashboard)
        self.assertIn(b"data-tour-open", dashboard)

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

    def test_optional_card_is_private_until_approval(self):
        self.bootstrap()
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        key = self.token("/admin", owner)
        self.assertIn(b'name="student_card"', self.client.get("/register").data)
        self.assertEqual(self.register(approved=False, student_card=(BytesIO(b"bad"), "card.jpg")).status_code, 400)
        self.assertIsNone(self.row())
        self.assertEqual(self.register("other@example.com", approved=False).status_code, 303)
        self.assertNotIn(b'class="button button-outline view-card"', owner.get("/admin").data)
        photo = BytesIO()
        Image.new("RGB", (900, 570), "blue").save(photo, format="PNG")
        photo.seek(0)
        self.assertEqual(self.register(approved=False, student_card=(photo, "card.png")).status_code, 303)
        uid = self.row()["id"]
        card = f"/admin/registrations/{uid}/card"
        self.assertIn(card.encode(), owner.get("/admin").data)
        self.assertNotIn(card.encode(), owner.get("/users").data)
        self.assertEqual(self.client.get(card).location, "/login")
        self.assertEqual(self.login().status_code, 401)
        self.assertEqual(self.login(OWNER).status_code, 303)
        self.assertEqual(self.client.get(card).status_code, 403)
        response = owner.get(card)
        self.assertEqual(response.mimetype, "image/jpeg")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertEqual(Image.open(BytesIO(response.data)).size, (900, 570))
        access = f"/users/{uid}/access"
        self.assertEqual(self.post(access, key, owner, source="pending", id_mode="id", student_id="xx").status_code, 400)
        self.assertEqual(owner.get(card).status_code, 200)
        self.assertEqual(self.post(access, key, owner, source="pending", id_mode="id", student_id="ID1234").status_code, 303)
        self.assertEqual(owner.get(card).status_code, 404)
        with self.app.app_context():
            self.assertIsNone(db().execute("SELECT 1 FROM registration_cards").fetchone())
        self.assertEqual(self.login(client=self.app.test_client(), mode="id", student_id="ID1234").location, DASHBOARD)

    def test_registration_requires_admin_assignment_even_with_legacy_match(self):
        from backend import accounts
        self.bootstrap()
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        key = self.token("/admin", owner)
        entry = dict(first_name="Sam", last_name="River", email=STUDENT, student_id="ID-00234")
        self.assertEqual(self.post("/admin/students", key, owner, **entry).status_code, 409)
        with self.app.app_context(), db() as conn:
            conn.execute("INSERT INTO student_directory(first_name,last_name,email,id_hash,masked_id) VALUES (?,?,?,?,?)",
                         ("Sam", "River", STUDENT, *accounts.protected_id(entry["student_id"])))
        self.assertNotIn(b'name="student_id"', self.client.get("/register").data)
        result = self.register(approved=False, role="ADMIN", portal="admin", **entry)
        self.assertEqual(result.location, "/login?registered=pending")
        self.assertIn(b"Waiting for admin approval", self.client.get(result.location).data)
        self.assertEqual(self.row()["role"], "USER")
        self.assertEqual(self.login(portal="admin").status_code, 401)
        self.assertEqual(self.login(mode="id", student_id="ID-00234").status_code, 401)
        self.assertEqual(self.client.get(DASHBOARD).location, "/login")
        inbox = "/admin/notifications"
        self.assertEqual(owner.get(inbox + "/count").json["admin_unread"], 1)
        notice = owner.get(inbox).data
        self.assertIn(b"Review registration", notice)
        self.assertNotIn(b"ID-00234", notice)
        self.assertNotIn(b"123456789", notice)
        self.post(f"/admin/registrations/{self.row()['id']}/read", key, owner)
        self.assertEqual(owner.get(inbox + "/count").json["admin_unread"], 0)
        pending = owner.get("/admin").data
        self.assertNotIn(STUDENT.encode(), pending)
        self.assertIn(b"sxxxxx@exxx.com", pending)
        self.assertIn(b"Add ID and approve", pending)
        target = f"/users/{self.row()['id']}/access"
        self.assertEqual(self.post(target, key, owner, id_mode="submitted").status_code, 400)
        self.assertEqual(self.post(target, key, owner, id_mode="id", student_id="xx").status_code, 400)
        self.assertEqual(self.login().status_code, 401)
        self.assertEqual(self.post(target, key, owner, source="pending", id_mode="id", student_id="ID-00234").status_code, 303)
        self.assertEqual(self.post(target, key, owner, source="pending", id_mode="none").status_code, 409)
        self.assertNotIn(STUDENT.encode(), owner.get("/admin").data)
        self.assertEqual(self.login(mode="id", student_id="ID-11234").status_code, 401)
        self.assertEqual(self.login(mode="id", student_id="ID-00234").location, DASHBOARD)
        self.assertEqual(self.client.get("/admin/students").status_code, 403)
        self.assertEqual(self.post("/admin/students", self.token("/profile"), **entry).status_code, 403)

    def test_registration_no_id_exception_requires_explicit_approval(self):
        self.bootstrap()
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        key = self.token("/admin", owner)
        self.register(approved=False)
        self.assertEqual(self.login().status_code, 401)
        target = f"/users/{self.row()['id']}/access"
        self.assertEqual(self.post(target, key, owner, source="pending", id_mode="none").status_code, 303)
        self.assertEqual(self.login().location, DASHBOARD)

    def test_student_id_reserved_until_account_deleted(self):
        self.bootstrap()
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        key = self.token("/admin", owner)
        value, replacement = "STU-00123", "replacement@example.org"

        def assign(email):
            return self.post(f"/users/{self.row(email)['id']}/access", key, owner, id_mode="id", student_id=value)

        self.register(approved=False)
        self.register(replacement, approved=False)
        target = f"/users/{self.row()['id']}"
        self.assertEqual(assign(STUDENT).status_code, 303)
        self.assertEqual(assign(replacement).status_code, 409)
        self.assertEqual(self.post(target, key, owner, role="USER", status="DISABLED").status_code, 303)
        self.assertEqual(assign(replacement).status_code, 409)
        self.assertEqual(self.post(target, key, owner, role="USER", status="ACTIVE").status_code, 303)
        self.assertEqual(self.post(target + "/access", key, owner, id_mode="pending").status_code, 303)
        self.assertEqual(assign(replacement).status_code, 409)
        self.assertEqual(self.post(target + "/delete", key, owner, role="USER",
                                   revision=self.revision(owner, target)).status_code, 303)
        self.assertEqual(assign(replacement).status_code, 303)
        self.assertEqual(self.login(replacement, mode="id", student_id=value).location, DASHBOARD)
        self.post("/profile/delete", self.token("/profile"), current_password=PASSWORD, confirm="delete")
        self.register("next@example.org", approved=False)
        self.assertEqual(assign("next@example.org").status_code, 303)

    def test_duplicate_directory_admin_and_legacy_student_ids(self):
        from backend import accounts
        self.bootstrap()
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        key = self.token("/admin", owner)
        other, value = "other@example.org", "S-001234"
        self.register(approved=False)
        self.post(f"/users/{self.row()['id']}/access", key, owner, id_mode="id", student_id=value)
        self.register(other, approved=False)
        uid = self.row(other)["id"]
        self.assertEqual(self.post("/admin/students", key, owner, first_name="Sam", last_name="River",
                                   email=other, student_id=value).status_code, 409)
        self.assertEqual(self.post("/users/admins", key, owner, name="Sam River", email=other,
                                   student_id=value).status_code, 409)
        self.assertEqual(self.post(f"/users/{uid}/access", key, owner, id_mode="id", student_id=value).status_code, 409)
        self.assertEqual(self.post(f"/users/{uid}/access", key, owner, id_mode="id", student_id="S-991234").status_code, 303)
        with self.app.app_context():
            with db() as conn:
                conn.execute("UPDATE login_access SET id_hash=?, masked_id=? WHERE user_id=?",
                             (*accounts.protected_id(value), uid))
                conn.execute("DELETE FROM student_id_reservations")
            init_db()
            init_db()
        self.assertEqual(self.login(other, mode="id", student_id=value).status_code, 401)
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
            self.assertNotIn(STUDENT.encode(), response.data)
            self.assertIn(b"sxxxxx@exxx.com", response.data)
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
        self.assertIn(b"Waiting for admin approval", self.login().data)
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
        self.assertIn(b"Invalid student ID format", sign_in(mode="id").data)
        mismatch = sign_in(mode="id", student_id="ST1234")
        self.assertEqual(mismatch.status_code, 401)
        self.assertIn(b"Incorrect student ID. Check", mismatch.data)
        self.assertNotIn(b"ST1234", mismatch.data)
        self.assertEqual(sign_in(mode="id", student_id="A12345").location, DASHBOARD)
        self.assertNotIn(b"XXX345", student.get(DASHBOARD).data)
        self.assertEqual(self.post(permission, token, owner, allow="1").status_code, 303)
        self.assertIn(b"Approve without ID", self.client.get("/users").data)
        self.assertEqual(self.post(other + "/access", key, id_mode="none").status_code, 303)
        self.assertEqual(self.post(permission, token, owner, allow="0").status_code, 303)
        self.assertEqual(self.post(other + "/access", key, id_mode="none").status_code, 403)
        self.assertEqual(student.get(DASHBOARD).location, "/login")
        missing = sign_in(mode="id", student_id="A12345")
        self.assertEqual(missing.status_code, 401)
        self.assertIn(b"choose No ID to use your existing approval", missing.data)
        self.assertEqual(sign_in().location, DASHBOARD)
        self.assertEqual(self.post(other + "/access", key, id_mode="pending").status_code, 303)
        self.assertEqual(student.get(DASHBOARD).location, "/login")
        self.assertEqual(sign_in().status_code, 401)
        self.assertEqual(self.post(target, token, owner, role="USER", status="ACTIVE").status_code, 303)
        self.assertEqual(self.client.get("/users").location, "/login")

    def test_shared_no_id_requests(self):
        self.bootstrap()
        self.register(approved=False)
        self.register("other@example.org", approved=False)
        self.register("staff@example.org", approved=False)
        owner, staff = self.app.test_client(), self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        inbox = "/admin/notifications"
        key = self.token(inbox, owner)
        self.post("/users/admins", key, owner, name="Sam River", email="staff@example.org", student_id="S1234")
        self.login("staff@example.org", staff, portal="admin")
        staff_key = self.token(inbox, staff)
        self.login(password="wrong")
        missing = self.login(mode="id", student_id="S1234")
        self.assertEqual(missing.status_code, 401)
        self.assertIn(b"No student ID was found for this account. Check your ID.", missing.data)
        self.assertNotIn(b"S1234", missing.data)
        self.login(portal="admin")
        for client, csrf in ((staff, staff_key), (owner, key)):
            for email in (STUDENT, "other@example.org", "staff@example.org"):
                self.post(f"/admin/registrations/{self.row(email)['id']}/read", csrf, client)
            self.assertEqual(client.get(inbox + "/count").json["admin_unread"], 0)
            if client is staff:
                self.assertEqual(owner.get(inbox + "/count").json["new_accounts"], 3)
        for _ in range(2):
            self.assertIn(b"Waiting for admin approval", self.login().data)
        self.assertIsNone(self.row()["last_login"])
        self.assertEqual(self.client.get(DASHBOARD).location, "/login")
        for client in (owner, staff):
            self.assertEqual(client.get(inbox + "/count").json["admin_unread"], 1)
            self.assertIn(b"Waiting for approval to log in without a student ID", client.get(inbox).data)
            self.assertIn(b"No ID requested", client.get("/admin").data)
        with self.app.app_context():
            item = db().execute("SELECT id FROM no_id_requests").fetchone()[0]
        url = f"/admin/no-id/{item}"
        self.assertEqual(self.post(url, staff_key, staff, decision="approve").status_code, 303)
        self.assertEqual(self.post(url, key, owner, decision="decline").status_code, 409)
        self.assertEqual(owner.get(inbox + "/count").json["admin_unread"], 0)
        self.assertEqual(self.login().location, DASHBOARD)
        other = self.app.test_client()
        self.login("other@example.org", other)
        with self.app.app_context():
            item = db().execute("SELECT id FROM no_id_requests").fetchone()[0]
        url = f"/admin/no-id/{item}"
        self.assertEqual(self.post(url, self.token("/profile"), decision="approve").status_code, 403)
        self.assertEqual(self.post(url, staff_key, staff, decision="decline").status_code, 303)
        self.assertIn(b"was declined", self.login("other@example.org", other).data)
        self.assertEqual(self.post(url, key, owner, decision="approve").status_code, 409)
        self.assertEqual(staff.get(inbox + "/count").json["admin_unread"], 0)
        self.assertNotIn(b"other@example.org", owner.get("/admin").data)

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

    def test_permanent_deletion_protects_owner_and_cleans_related_data(self):
        self.bootstrap()
        self.register()
        uid = self.row()["id"]
        owner_id = self.row(OWNER)["id"]
        self.login()
        student_token = self.token("/profile")
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        token = self.token("/users", owner)
        path = f"/users/{uid}/delete"
        self.assertEqual(self.post(path, student_token, email=STUDENT, role="USER").status_code, 403)
        self.assertEqual(self.post(f"/users/{owner_id}/delete", token, owner,
                                   email=OWNER, role="SUPER_ADMIN").status_code, 403)
        self.assertEqual(self.post(path, token, owner, email=OWNER, role="USER").status_code, 409)
        with self.app.app_context(), db() as conn:
            for user in (uid, owner_id):
                conn.execute("INSERT INTO wallet_transactions(user_id,description,amount_millimes) VALUES (?,'A',100)", (user,))
                conn.execute("INSERT INTO listings(id,owner_id,title,description,category,condition) VALUES (?,?,'A','B','C','D')",
                             (user, user))
            conn.execute("INSERT INTO proposals(listing_id,offer_id,sender_id,recipient_id) VALUES (?,?,?,?)",
                         (owner_id, uid, uid, owner_id))
            conn.execute("INSERT INTO academic_resources(owner_id,title,subject,kind,content) VALUES (?,'A','B','Course',?)",
                         (uid, b"test"))
            conn.execute("INSERT INTO notifications(user_id,category,message) VALUES (?,'CAMPUS','hello')", (uid,))
        self.assertEqual(self.post(path, token, owner, revision=self.revision(owner, f"/users/{uid}"),
                                   role="USER").status_code, 303)
        self.assertIsNone(self.row())
        self.assertEqual(self.client.get(DASHBOARD).location, "/login")
        with self.app.app_context():
            self.assertFalse(db().execute("PRAGMA foreign_key_check").fetchall())
            for table in ("wallet_transactions", "listings"):
                self.assertEqual(db().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 1)
            for table in ("academic_resources", "notifications", "proposals"):
                self.assertEqual(db().execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0], 0)
        self.assertEqual(self.register().status_code, 409)
        self.register("new@example.org")
        self.assertGreater(self.row("new@example.org")["id"], uid)

    def test_deletion_inbox_is_private_and_only_owner_decides(self):
        self.bootstrap()
        self.register()
        self.register("staff@example.org")
        self.register("second@example.org")
        uid = self.row()["id"]
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        inbox = "/admin/notifications"
        token = self.token(inbox, owner)
        staff, second = self.app.test_client(), self.app.test_client()
        for client, email in [(staff, "staff@example.org"), (second, "second@example.org")]:
            self.post("/users/admins", token, owner, name="Sam River", email=email, student_id=email.split("@")[0] + "12345")
            self.assertEqual(self.login(email, client, portal="admin").location, "/admin")
        key = self.token(inbox, staff)
        self.login()
        self.assertEqual(self.client.get(inbox).status_code, 403)
        self.assertIn(b"Request deletion", staff.get("/users").data)
        self.assertNotIn(b"Delete user", staff.get("/users").data)
        self.assertEqual(self.post(f"/users/{uid}/delete", key, staff, email=STUDENT, role="USER").status_code, 403)
        self.assertEqual(self.post(f"/users/{self.row(OWNER)['id']}/request-deletion", key, staff).status_code, 403)
        path = f"/users/{uid}/request-deletion"
        for _ in range(2):
            self.assertEqual(self.post(path, key, staff).location, inbox)
        self.assertEqual(owner.get(inbox).data.count(b"Approve deletion"), 1)
        self.assertNotIn(STUDENT.encode(), second.get(inbox).data.split(b"Deletion requests")[-1])
        self.assertEqual(self.client.get(DASHBOARD).status_code, 200)
        decision = inbox + "/1/decision"
        self.assertEqual(self.post(decision, key, staff, decision="approve").status_code, 403)
        self.assertEqual(self.post(decision, token, owner, decision="reject").status_code, 303)
        self.assertEqual(self.client.get(DASHBOARD).status_code, 200)
        self.assertIn(b"Rejected", staff.get(inbox).data)
        self.assertEqual(self.post(inbox + "/1/read", self.token(inbox, second), second).status_code, 404)
        self.assertEqual(self.post(inbox + "/1/read", key, staff).status_code, 303)
        self.assertEqual(self.post(decision, token, owner, decision="approve").status_code, 409)
        self.post(path, key, staff)
        with self.app.app_context():
            last = db().execute("SELECT id FROM deletion_requests WHERE state='pending'").fetchone()[0]
        self.assertEqual(self.post(f"{inbox}/{last}/decision", token, owner, decision="approve").status_code, 303)
        self.assertIsNone(self.row())
        self.assertEqual(self.client.get(DASHBOARD).location, "/login")
        self.assertIn(b"Account deleted.", staff.get(inbox).data)
        self.assertNotIn(b"Account deleted.", second.get(inbox).data)

    def test_admin_email_visibility_and_stale_forms(self):
        self.bootstrap()
        self.register()
        self.register("staff@example.org", approved=False)
        self.register("peer@example.org", approved=False)
        owner, staff = self.app.test_client(), self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        token = self.token("/admin", owner)
        for name in ("staff", "peer"):
            self.assertEqual(self.post("/users/admins", token, owner, name="Sam River",
                                       email=name + "@example.org", student_id=name + "1234").status_code, 303)
        self.login("staff@example.org", staff, portal="admin")
        uid = self.row()["id"]
        target = f"/users/{uid}"
        peer = f"/users/{self.row('peer@example.org')['id']}"
        self.post(target + "/request-deletion", self.token("/users", staff), staff)
        revision = self.revision(owner, target)
        self.assertEqual(self.post("/admin/students", token, owner, user_id=uid,
                                   revision=revision, student_id="SAM1234").status_code, 303)
        for client, own, other in ((owner, OWNER, "staff@example.org"), (staff, "staff@example.org", OWNER)):
            for page in ("/users", "/users?view=admins", target, peer, "/admin/students", "/admin/notifications"):
                html = client.get(page).data
                for private in (other, STUDENT, "peer@example.org"):
                    self.assertNotIn(private.encode(), html, page)
                if page in ("/users", "/users?view=admins"):
                    self.assertIn(own.encode(), html)
                    self.assertIn(b"pxxxxx@exxx.org", html)
                if page in (target, "/admin/students", "/admin/notifications"):
                    self.assertIn(b"sxxxxx@exxx.com", html)
        with self.app.app_context(), db() as conn:
            conn.execute("UPDATE users SET email=? WHERE id=?", ("sam@example.com", uid))
        self.assertEqual(self.post(target + "/delete", token, owner, role="USER", revision=revision).status_code, 409)
        self.assertIsNotNone(self.row("sam@example.com"))

    def test_super_admin_privacy_and_admin_deletion_boundaries(self):
        # A promoted account still has a registration, unlike a newly bootstrapped owner.
        self.register(OWNER, approved=False, first_name="Campus", last_name="Owner")
        with patch("backend.bootstrap.getpass.getpass", return_value=PASSWORD):
            result = self.app.test_cli_runner().invoke(
                args=["init-super-admin", "--existing"], input=OWNER + "\n",
            )
        self.assertEqual(result.exit_code, 0, result.output)
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        token = self.token("/admin", owner)
        owner_path = f"/users/{self.row(OWNER)['id']}"
        for name in ("staff", "second"):
            email = name + "@example.org"
            self.register(email, approved=False)
            self.assertEqual(self.post("/users/admins", token, owner, name="Sam River",
                                       email=email, student_id=name + "1234").status_code, 303)
        peer = f"/users/{self.row('second@example.org')['id']}"
        self.login("staff@example.org", portal="admin")
        key = self.token("/admin")
        self.assertEqual(self.post("/admin/students", token, owner, first_name="Campus", last_name="Owner",
                                   email=OWNER, student_id="OWN-987").status_code, 303)
        self.assertIn(b"XXXX987", owner.get("/admin/students").data)
        self.assertEqual(self.post("/admin/students/1/remove", key).status_code, 404)
        self.assertEqual(self.client.get(owner_path).status_code, 403)
        self.assertEqual(self.client.get("/admin/notifications/count").json["new_accounts"], 2)
        for page in ("/admin", "/users", "/users?view=admins", "/admin/students", "/admin/notifications"):
            response = self.client.get(page)
            self.assertEqual(response.status_code, 200)
            for private in (OWNER.encode(), b"XXXX987", b"Campus Owner", b"Delete admin"):
                self.assertNotIn(private, response.data)
        for path, email, role in [(owner_path, OWNER, "SUPER_ADMIN"), (peer, "second@example.org", "ADMIN")]:
            self.assertEqual(self.post(path + "/delete", key, email=email, role=role).status_code, 403)
            self.assertEqual(self.post(path + "/request-deletion", key).status_code, 403)
            self.assertEqual(self.post(path, key, role="USER", status="DISABLED").status_code, 403)
            self.assertEqual(self.row(email)["role"], role)
        self.assertIn(b"Delete admin", owner.get("/users?view=admins").data)
        self.assertIn(b"Delete admin", owner.get(peer).data)
        self.assertNotIn(b"Delete admin", self.client.get(peer).data)
        self.assertIn(OWNER.encode(), owner.get(owner_path).data)
        self.assertEqual(self.post(peer + "/delete", token, owner, revision=self.revision(owner, peer),
                                   role="ADMIN").status_code, 303)
        self.assertIsNone(self.row("second@example.org"))

    def test_admin_removal_and_stale_deletion_requests(self):
        self.bootstrap()
        self.register()
        self.register("staff@example.org")
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        token = self.token("/admin", owner)
        self.post("/users/admins", token, owner, name="Sam River", email="staff@example.org", student_id="A12345")
        self.login("staff@example.org", portal="admin")
        staff = self.row("staff@example.org")["id"]
        target = self.row()["id"]
        self.post(f"/users/{target}/request-deletion", self.token("/admin"))
        self.post(f"/users/{target}", token, owner, role="USER", status="DISABLED")
        self.assertIn(b"Request cancelled", self.client.get("/admin/notifications").data)
        self.assertEqual(self.post("/admin/notifications/1/decision", token, owner, decision="approve").status_code, 409)
        self.assertEqual(self.post(f"/users/{staff}/delete", token, owner,
                                   role="ADMIN", revision=self.revision(owner, f"/users/{staff}")).status_code, 303)
        self.assertEqual(self.client.get("/admin").location, "/login")
        self.assertIsNone(self.row("staff@example.org"))
        self.assertIsNotNone(self.row())

    def test_shared_admin_chat_history_and_access(self):
        self.bootstrap()
        self.register()
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        chat = "/admin/chat"
        messages = chat + "/messages"
        key = self.token(chat, owner)
        self.assertEqual(self.client.get(chat).location, "/login")
        self.login()
        self.assertEqual(self.client.get(messages).status_code, 403)
        self.assertEqual(self.post(messages, self.token("/profile"), body="hi").status_code, 403)
        self.assertEqual(owner.post(messages, data={"body": "hi"}).status_code, 403)
        for body in ("   ", "x" * 2001):
            self.assertEqual(self.post(messages, key, owner, body=body).status_code, 400)
        self.assertEqual(self.post(messages, key, owner, body="  First message  ").status_code, 204)
        self.post("/users/admins", key, owner, name="Sam River", email=STUDENT, student_id="ST1234")
        self.login(portal="admin")
        staff_key = self.token(chat)
        count = "/admin/notifications/count"
        self.assertEqual(self.client.get(count).json["chat_unread"], 1)
        first = self.client.get(messages).json["messages"][0]
        self.assertEqual(first["body"], "First message")
        self.assertFalse(first["mine"])
        self.assertNotIn("email", first)
        self.assertEqual(self.post(chat + "/read", staff_key, last=first["id"]).status_code, 204)
        self.assertEqual(self.client.get(count).json["chat_unread"], 0)
        self.assertEqual(self.post(messages, staff_key, body="Thanks!").status_code, 204)
        self.assertEqual(owner.get(count).json["chat_unread"], 1)
        self.assertEqual(owner.get(messages + "?after=1").json["messages"][0]["body"], "Thanks!")
        self.assertEqual(self.client.get(messages + "?before=2").json["messages"], [first])
        self.assertEqual(owner.get(messages + "?before=-1").status_code, 400)
        with self.app.app_context(), db() as conn:
            conn.executemany("INSERT INTO admin_messages(sender_id,body) VALUES (?,?)",
                             [(self.row()["id"], str(i)) for i in range(41)])
        page = owner.get(messages).json
        self.assertTrue(page["more"])
        self.assertEqual(len(page["messages"]), 40)
        self.assertEqual(page["messages"][-1]["body"], "40")
        own = messages + "/2/delete"
        self.assertEqual(self.client.post(own).status_code, 403)
        self.assertEqual(self.post(own, key, owner).status_code, 404)
        self.assertEqual(self.post(messages + "/1/delete", staff_key).status_code, 404)
        self.assertEqual(self.post(own, staff_key).status_code, 204)
        self.assertEqual(self.post(own, staff_key).status_code, 404)
        changes = owner.get(messages, query_string={"after": 43, "revision": page["revision"]}).json
        self.assertEqual(changes["deleted"], [2])
        self.assertEqual(changes["messages"], [])
        self.assertEqual(owner.get(messages + "?before=3").json["messages"][0]["body"], "First message")
        self.assertEqual(self.post(messages + "/1/delete", key, owner).status_code, 204)
        self.assertEqual(self.client.get(messages + "?before=3").json["messages"], [])
        user_mode = self.app.test_client()
        self.login(client=user_mode, mode="id", student_id="ST1234")
        self.assertEqual(user_mode.get(chat).status_code, 403)
        self.assertEqual(user_mode.get(messages).status_code, 403)
        self.assertEqual(self.post(messages + "/3/delete", self.token("/profile", user_mode), user_mode).status_code, 403)
        self.post(f"/users/{self.row()['id']}", key, owner, role="USER", status="ACTIVE")
        self.assertEqual(self.client.get(messages).location, "/login")
        self.assertNotEqual(self.post(messages, staff_key, body="late").status_code, 204)

    def test_link_student_id_from_no_id_profile(self):
        self.bootstrap()
        self.register()
        self.login()
        owner, other = self.app.test_client(), self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        self.login(client=other)
        token = self.token("/profile")
        directory = "/admin/students"
        key = self.token(directory, owner)
        path = "/profile/student-id"
        value = "EPI-987654"
        self.assertIn(b"Student ID not found", self.post(path, token, student_id=value).data)
        entry = dict(email=STUDENT, first_name="Sam", last_name="River", student_id=value)
        self.assertEqual(self.post(directory, key, owner, **{**entry, "first_name": "Other"}).status_code, 409)
        self.assertEqual(self.post(directory, key, owner, **entry).status_code, 303)
        self.assertEqual(self.post(path, token, student_id="BAD123").status_code, 400)
        self.assertEqual(self.post(path, token, student_id=value).status_code, 303)
        self.assertEqual(other.get("/profile").location, "/login")
        profile = self.client.get("/profile").data
        self.assertIn(value.encode(), profile)
        self.assertIn(b"XXXXXXX654", profile)
        self.assertNotIn(value.encode(), self.client.get(DASHBOARD).data)
        self.assertNotIn(value.encode(), owner.get("/users").data)
        self.assertNotIn(b"XXXXXXX654", owner.get(directory).data)
        with self.app.app_context():
            encrypted = db().execute("SELECT encrypted_id FROM profile_student_ids").fetchone()[0]
            self.assertNotIn(value.encode(), encrypted)
        self.assertEqual(self.post(path, self.token("/profile"), student_id="OTHER").status_code, 409)
        self.post("/logout", self.token("/profile"))
        with self.app.app_context():
            self.assertIsNone(db().execute("SELECT 1 FROM profile_student_ids").fetchone())
        self.assertEqual(self.login().status_code, 401)
        self.assertEqual(self.login(mode="id", student_id=value).status_code, 303)
        self.assertIn(value.encode(), self.client.get("/profile").data)

    def test_missing_profile_encryption_keeps_login_and_id_checks(self):
        from backend import accounts
        from backend.security import profile_encryption

        self.register(approved=False)
        with self.app.app_context(), db() as conn:
            conn.execute("INSERT INTO login_access SELECT id, ?, ? FROM users",
                         accounts.protected_id("TEST-5678"))
        profile_encryption.cache_clear()
        self.addCleanup(profile_encryption.cache_clear)
        with patch.dict("sys.modules", {"cryptography": None}):
            self.assertEqual(self.client.get("/login").status_code, 200)
            self.assertEqual(self.login(mode="id", student_id="WRONG").status_code, 401)
            with self.assertLogs(self.app.logger, level="WARNING"):
                self.assertEqual(self.login(mode="id", student_id="TEST-5678").location, DASHBOARD)
            page = self.client.get("/profile")
            self.assertEqual(page.status_code, 200)
            self.assertIn(b"XXXXXX678", page.data)
            self.assertNotIn(b"TEST-5678", page.data)
            with self.app.app_context():
                self.assertIsNone(db().execute("SELECT 1 FROM profile_student_ids").fetchone())

    def test_profile_self_deletion(self):
        self.bootstrap()
        self.register()
        self.login()
        owner = self.app.test_client()
        self.login(OWNER, owner, portal="admin")
        path = "/profile/delete"
        fields = dict(current_password=PASSWORD, confirm="delete")
        self.assertNotIn(b"Delete my account", owner.get("/profile").data)
        self.assertEqual(self.post(path, self.token("/profile", owner), owner, **fields).status_code, 403)
        self.assertIn(b"Delete my account", self.client.get("/profile").data)
        token = self.token("/profile")
        self.assertEqual(self.client.post(path, data=fields).status_code, 403)
        self.assertEqual(self.post(path, token, current_password=PASSWORD).status_code, 403)
        self.assertEqual(self.post(path, token, current_password="wrong", confirm="delete").status_code, 400)
        self.assertEqual(self.post(path, token, user_id=self.row(OWNER)["id"], **fields).location, "/login?deleted=1")
        self.assertIsNone(self.row())
        self.assertIsNotNone(self.row(OWNER))
        self.assertEqual(self.client.get("/profile").location, "/login")
        self.assertEqual(self.register().status_code, 409)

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
