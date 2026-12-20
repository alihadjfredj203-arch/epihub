import base64
import json
import os
import re
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import accounts, create_app
from backend.db import db, write_transaction

START = "/forgot-password"
VERIFY = START + "/verify"
RESET = START + "/reset"
EMAIL = "student@example.org"
OLD = "My old password here"
NEW = "My new password here"


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = create_app(dict(TESTING=True, DATABASE=Path(directory.name) / "app.sqlite3"))
        self.client = self.app.test_client()
        with self.app.app_context(), write_transaction():
            accounts.insert_user(("Test", "User", EMAIL, None), accounts.password_hash(OLD))
        env = patch.dict(os.environ, EPIHUB_RESET_SECRET="x"*40,
                         MAILJET_API_KEY="mock-key", MAILJET_SECRET_KEY="mock-secret",
                         EPIHUB_MAIL_FROM="sender@example.org")
        env.start()
        self.addCleanup(env.stop)
        mock = patch("backend.recovery.build_opener")
        self.sender = mock.start().return_value.open
        self.response = self.sender.return_value.__enter__.return_value
        self.response.read.return_value = b'{"Messages":[{"Status":"success"}]}'
        self.addCleanup(mock.stop)

    def post(self, path, client=None, **fields):
        client = client or self.client
        page = client.get(path)
        self.assertEqual(page.status_code, 200)
        token = re.search(rb'name="csrf_token" value="([^"]+)"', page.data)[1].decode()
        response = client.post(path, data=dict(csrf_token=token, **fields))
        response.close()
        return response

    def send(self):
        self.assertEqual(self.post(START, email=EMAIL.upper()).location, VERIFY)
        req = self.sender.call_args.args[0]
        self.assertEqual(req.full_url, "https://api.mailjet.com/v3.1/send")
        auth = base64.b64encode(b"mock-key:mock-secret").decode()
        self.assertEqual(req.get_header("Authorization"), f"Basic {auth}")
        payload, = json.loads(req.data)["Messages"]
        self.assertEqual(payload["From"], {"Name": "EPIHUB", "Email": "sender@example.org"})
        self.assertEqual(payload["To"], [{"Email": EMAIL}])
        code = re.search(r"\b[0-9]{6}\b", payload["TextPart"])[0]
        self.assertIn(code, payload["HTMLPart"])
        return code

    def update(self, sql, *args):
        with self.app.app_context(), write_transaction() as conn:
            conn.execute(sql, args)

    def test_reset_for_all_roles_and_session_revocation(self):
        for role in accounts.ROLES:
            with self.subTest(role=role):
                self.update("UPDATE users SET role=?,password_hash=?", role, accounts.password_hash(OLD))
                self.update("DELETE FROM login_limits")
                self.update("DELETE FROM login_access")
                if role != "SUPER_ADMIN":
                    self.update("INSERT INTO login_access SELECT id, ?, ? FROM users",
                                *accounts.protected_id("TEST-123"))
                options = dict(portal="user", id_mode="none" if role == "SUPER_ADMIN" else "id", student_id="TEST-123")
                other = self.app.test_client()
                self.assertEqual(self.post("/login", other, **options, email=EMAIL, password=OLD).status_code, 303)
                code = self.send()
                with self.app.app_context():
                    row = db().execute("SELECT code_mac FROM password_resets").fetchone()
                    self.assertEqual(len(row[0]), 64)
                self.assertEqual(self.post(VERIFY, digit=list(code)).location, RESET)
                self.assertEqual(self.client.get(VERIFY).location, START)
                self.assertEqual(self.app.test_client().get(RESET).location, START)
                for password, confirmation in [(NEW, OLD), ("short", "short")]:
                    self.assertEqual(self.post(RESET, password=password, confirmation=confirmation).status_code, 400)
                response = self.post(RESET, password=NEW, confirmation=NEW)
                self.assertIn(b"Password reset successfully", self.client.get(response.location).data)
                self.assertEqual(self.client.get(RESET).location, START)
                self.assertEqual(other.get("/profile").location, "/login")
                self.assertEqual(self.post("/login", other, **options, email=EMAIL, password=OLD).status_code, 401)
                self.assertEqual(self.post("/login", other, **options, email=EMAIL, password=NEW).status_code, 303)
                with self.app.app_context():
                    self.assertEqual(db().execute("SELECT role FROM users").fetchone()[0], role)
                    self.assertEqual(db().execute("SELECT count(*) FROM password_resets").fetchone()[0], 0)

    def test_enumeration_and_disabled(self):
        unknown = self.post(START, email="unknown@example.org")
        self.assertEqual(unknown.location, VERIFY)
        self.assertIn(b"If the address matches", self.client.get(VERIFY).data)
        self.update("UPDATE users SET status='DISABLED'")
        self.assertEqual(self.post(START, email=EMAIL).location, unknown.location)
        self.sender.assert_not_called()

    def test_attempt_limit_and_unauthorized_post(self):
        self.assertEqual(self.client.post(START, data={"email": EMAIL}).status_code, 403)
        code = self.send()
        csrf = re.search(rb'name="csrf_token" value="([^"]+)"', self.client.get(VERIFY).data)[1].decode()
        self.assertEqual(self.client.post(RESET, data=dict(csrf_token=csrf, password=NEW,
                                                          confirmation=NEW)).location, START)
        wrong = "111111" if code != "111111" else "222222"
        for attempt in [wrong]*5 + [code]:
            self.assertEqual(self.post(VERIFY, digit=list(attempt)).status_code, 400)
        self.assertEqual(self.client.get(RESET).location, START)

    def test_resend_limits_replacement_and_expiry(self):
        now = int(time.time())
        with patch("backend.recovery.secrets.randbelow", return_value=123):
            code = self.send()
        self.assertEqual(code, "000123")
        self.post(VERIFY, action="resend")
        self.post(START, self.app.test_client(), email=EMAIL)
        self.assertEqual(self.sender.call_count, 1)
        with patch("time.time", return_value=now+61), patch("backend.recovery.secrets.randbelow", return_value=456):
            self.post(VERIFY, action="resend")
            self.assertEqual(self.post(VERIFY, digit=list(code)).status_code, 400)
        for minute in range(2, 6):
            with patch("time.time", return_value=now+61*minute):
                self.post(VERIFY, action="resend")
        self.assertEqual(self.sender.call_count, 4)
        last = json.loads(self.sender.call_args.args[0].data)["Messages"][0]["TextPart"]
        with patch("time.time", return_value=now+800):
            self.assertEqual(self.post(VERIFY, digit=list(re.search(r"\d{6}", last)[0])).status_code, 400)

    def test_grant_expiration_and_invalidation(self):
        self.post(VERIFY, digit=list(self.send()))
        with patch("time.time", return_value=time.time()+301):
            self.assertEqual(self.client.get(RESET).location, START)
        self.update("UPDATE users SET email=?", "changed@example.org")
        self.assertEqual(self.client.get(RESET).location, START)

    def test_mailjet_rejection_is_private(self):
        self.response.read.return_value = b'{"Messages":[{"Status":"error","Errors":["private detail"]}]}'
        with self.assertLogs("backend", level="ERROR") as logs:
            self.assertEqual(self.post(START, email=EMAIL).location, VERIFY)
        self.assertNotIn("private detail", str(logs.output))
        self.assertNotIn("mock-secret", str(logs.output))

    def test_missing_configuration_and_delivery_failure(self):
        with patch.dict(os.environ, MAILJET_SECRET_KEY=""):
            self.assertEqual(self.post(START, email=EMAIL).status_code, 503)
        self.sender.assert_not_called()
        with patch.dict(os.environ, EPIHUB_RESET_SECRET=""):
            self.assertEqual(self.post(START, email=EMAIL).status_code, 503)
        self.sender.side_effect = TimeoutError()
        with self.assertLogs("backend", level="ERROR") as logs:
            self.assertEqual(self.post(START, email=EMAIL).location, VERIFY)
        self.assertNotIn(EMAIL, str(logs.output))
        self.assertNotIn("mock-key", str(logs.output))
