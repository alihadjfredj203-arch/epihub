import io
import re
import tempfile
import unittest
from datetime import date
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile
import json
from pathlib import Path

from PIL import Image

from backend import create_app
from backend.db import db, init_db
from backend.local import phone_app

PASSWORD = "This is a test passphrase"
MARKET = "/pages/marketplace.html"
DASHBOARD = "/pages/dashboard.html"


class ModuleTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.app = create_app({"DATABASE": Path(directory.name) / "test.sqlite3", "TESTING": True})

    def token(self, client, path="/profile"):
        response = client.get(path)
        self.assertEqual(response.status_code, 200)
        return re.search(rb'name="csrf_token" value="([^"]+)"', response.data)[1].decode()

    def post(self, client, path, token=None, **data):
        return client.post(path, data={"csrf_token": token or self.token(client), **data})

    def student(self, name, phone=""):
        client = self.app.test_client()
        email = f"{name}@example.com"
        response = self.post(client, "/register", self.token(client, "/register"),
                             first_name=name.title(), last_name="Student", email=email,
                             phone_number=phone, password=PASSWORD, confirmation=PASSWORD)
        self.assertEqual(response.status_code, 303)
        with self.app.app_context(), db() as connection:
            connection.execute("INSERT INTO login_access(user_id) SELECT id FROM users WHERE email = ?", (email,))
        self.assertEqual(self.post(client, "/login", self.token(client, "/login"), portal="user", id_mode="none",
                                   email=email, password=PASSWORD).status_code, 303)
        return client

    def test_places_require_login(self):
        guest = self.app.test_client()
        self.assertNotIn(b'href="/places"', guest.get("/").data)
        for path in ("/places", "/places?place=1", "/places/1/photo"):
            self.assertEqual(guest.get(path).location, "/login")
        token = self.token(guest, "/login")
        for path in ("/places", "/places/1/reviews"):
            self.assertEqual(self.post(guest, path, token).status_code, 401)

    def test_google_maps_coordinates_without_address(self):
        author = self.student("mall")
        token = self.token(author, "/places")
        data = dict(name="Mall of Sousse", category="Other", description="Very good")
        for coordinates in ("35°54'12.6\"N 10°32'37.5\"E*", "35°54′12.6″S, 10°32′37.5″W"):
            result = self.post(author, "/places", token, coordinates=coordinates, **data)
            self.assertEqual(result.status_code, 303)
            with self.app.app_context():
                place = db().execute("SELECT * FROM places ORDER BY id DESC LIMIT 1").fetchone()
                sign = 1 if "N" in coordinates else -1
                self.assertAlmostEqual(place["latitude"], sign * 35.9035)
                self.assertAlmostEqual(place["longitude"], sign * 10.54375)
                self.assertEqual(place["area"], "")
        for invalid in ("35°60′12″N 10°32′37″E", "35°54′60″N 10°32′37″E", "90°01′00″N 10°32′37″E"):
            self.assertEqual(self.post(author, "/places", token, coordinates=invalid, **data).status_code, 400)

    def test_places_coordinates_and_student_reviews(self):
        author = self.student("author")
        self.assertIn(b'class="service-card" href="/places"', author.get(DASHBOARD).data)
        page = author.get("/places").data
        self.assertIn(b'name="coordinates"', page)
        self.assertNotIn(b'name="longitude"', page)
        self.assertNotIn(b'name="latitude"', page)
        data = dict(name="Medina", category="Landscapes", area="Sousse",
                    coordinates="35.82, 10.63", description="Great view")
        self.assertEqual(author.post("/places", data=data).status_code, 403)
        token = self.token(author, "/places")
        for value in ("nan, 10", "35,181", "-91, 10", "35", "35,10,23", ""):
            self.assertEqual(self.post(author, "/places", token, **dict(data, coordinates=value)).status_code, 400)
        self.assertEqual(self.post(author, "/places", token, **dict(data, category="bad")).status_code, 400)
        image = io.BytesIO()
        Image.new("RGB", (50, 50)).save(image, "PNG")
        image.seek(0)
        result = self.post(author, "/places", token, **data, photo=(image, "place.png"))
        self.assertEqual(result.status_code, 303)
        self.assertEqual(author.get("/places/1/photo").mimetype, "image/jpeg")
        self.assertIn(b'data-lat="35.82" data-lng="10.63"', author.get(result.location).data)
        path = "/places/1/reviews"
        for value in ("-1", "6", "1.5"):
            self.assertEqual(self.post(author, path, token, stars=value, comment="Bad").status_code, 400)
        self.assertEqual(self.post(author, path, token, stars="0", comment="<tag>").status_code, 303)
        self.assertIn(b"&lt;tag&gt;", author.get(result.location).data)
        student = self.student("visitor")
        self.assertEqual(self.post(student, path, stars="5", comment="Great").status_code, 303)
        self.assertIn(b"2.5/5", student.get(result.location).data)
        self.assertEqual(self.post(author, path, token, stars="3", comment="Updated").status_code, 303)
        self.assertIn(b"4.0/5", author.get(result.location).data)

    def listing(self, client, title):
        picture = io.BytesIO()
        Image.new("RGB", (64, 64), "red").save(picture, "PNG")
        picture.seek(0)
        self.assertEqual(self.post(client, "/marketplace/publish", title=title,
                                   description="Available for exchange", category="Books", condition="Good",
                                   image=(picture, "item.png")).status_code, 303)
        with self.app.app_context():
            return db().execute("SELECT id FROM listings WHERE title = ?", (title,)).fetchone()["id"]

    def member(self, name):
        client = self.student(name)
        self.assertEqual(self.post(client, "/community/rules", accept="yes").status_code, 303)
        return client

    def moderator(self, name, role="ADMIN"):
        from backend.accounts import protected_id
        self.student(name)
        email = name + "@example.com"
        with self.app.app_context(), db() as conn:
            conn.execute("UPDATE users SET role=? WHERE email=?", (role, email))
            conn.execute("UPDATE login_access SET id_hash=?,masked_id=? WHERE user_id=(SELECT id FROM users WHERE email=?)",
                         (*protected_id("ID-" + name), email))
        admin = self.app.test_client()
        self.assertEqual(self.post(admin, "/login", self.token(admin, "/login"), portal="admin",
                                   email=email, password=PASSWORD).status_code, 303)
        return admin

    def test_profile_photo_lifecycle_and_visibility(self):
        alice, bob = self.member("alice"), self.member("bob")
        path = "/profile/photo"

        def picture(color):
            stream = io.BytesIO()
            Image.new("RGB", (800, 400), color).save(stream, "PNG")
            stream.seek(0)
            return stream, "avatar.png"

        def photo_url():
            return re.search(rb'src="(/profile/photos/[^"]+)"', alice.get("/profile").data)[1].decode()

        self.assertEqual(alice.post(path, data={"photo": picture("red")}).status_code, 403)
        self.assertEqual(self.post(alice, path, photo=picture("red")).status_code, 303)
        original = photo_url()
        self.assertIn(original.encode(), alice.get(DASHBOARD).data)
        self.assertEqual(self.app.test_client().get(original).location, "/login")
        response = bob.get(original)
        self.assertEqual(response.mimetype, "image/jpeg")
        with Image.open(io.BytesIO(response.data)) as avatar:
            self.assertEqual(avatar.size, (320, 320))
        self.assertEqual(self.post(alice, path, photo=(io.BytesIO(b"bad"), "bad.jpg")).status_code, 400)
        self.assertEqual(self.post(alice, path, photo=(io.BytesIO(bytes(4*1024*1024+1)), "big.png")).status_code, 400)
        self.assertEqual(self.post(bob, path + "/remove", user_id=1).status_code, 303)
        self.assertEqual(photo_url(), original)
        self.post(alice, "/community/publish", body="An update")
        self.post(alice, "/community/1/comment", body="More details")
        self.assertEqual(bob.get("/community").data.count(original.encode()), 2)
        self.post(alice, path, photo=picture("blue"))
        replacement = photo_url()
        self.assertNotEqual(original, replacement)
        self.assertEqual(bob.get(original).status_code, 404)
        self.assertEqual(bob.get("/community").data.count(replacement.encode()), 2)
        self.assertEqual(self.post(alice, path + "/remove").status_code, 303)
        self.assertEqual(bob.get(replacement).status_code, 404)
        self.assertNotIn(b"/profile/photos/", alice.get("/profile").data)
        self.post(alice, path, photo=picture("green"))
        last = photo_url()
        self.post(alice, "/profile/delete", current_password=PASSWORD, confirm="delete")
        self.assertEqual(bob.get(last).status_code, 404)

    def test_super_admin_community_protection(self):
        owner_admin = self.moderator("owner", "SUPER_ADMIN")
        staff = self.moderator("staff")
        reader = self.member("reader")

        def community_login(name):
            client = self.app.test_client()
            response = self.post(client, "/login", self.token(client, "/login"), portal="user",
                                 email=name + "@example.com", password=PASSWORD, id_mode="id", student_id="ID-" + name)
            self.assertEqual(response.status_code, 303)
            self.assertEqual(self.post(client, "/community/rules", accept="yes").status_code, 303)
            return client

        owner = community_login("owner")
        self.post(owner, "/community/publish", body="Owner post")
        self.post(reader, "/community/publish", body="Reader post")
        self.post(owner, "/community/2/comment", body="Owner reply")
        self.post(reader, "/community/1/comment", body="Reader reply")
        for client in (reader, community_login("staff")):
            feed = client.get("/community").data
            for path in ("/community/1", "/community/2/comments/1"):
                self.assertNotIn((path + "/report").encode(), feed)
                self.assertEqual(self.post(client, path + "/report", reason="Test").status_code, 403)
                self.assertIn(self.post(client, path + "/delete").status_code, (403, 404))
            self.assertIn(b"/community/1/comments/2/report", feed)
            self.assertIn(b"/community/2/report", feed)

        # Simulate open reports, hidden content and sanctions predating the protection.
        with self.app.app_context(), db() as conn:
            uid = conn.execute("SELECT id FROM users WHERE role='SUPER_ADMIN'").fetchone()[0]
            self.assertEqual(conn.execute("SELECT count(*) FROM content_reports").fetchone()[0], 0)
            conn.execute("""INSERT INTO content_reports(reporter,publication,reason)
                            SELECT author,1,'Old report' FROM publications WHERE id=2""")
            conn.execute("INSERT INTO community_hidden(publication,comment,reason) VALUES (2,1,'Old decision')")
            conn.execute("""INSERT INTO community_bans(user_id,publication,reason,stage,state,started_at,ends_at)
                            VALUES (?,3,'Old ban',1,'active',CURRENT_TIMESTAMP,'2099-01-01')""", (uid,))
            conn.execute("""INSERT INTO community_bans(user_id,publication,reason,stage,state)
                            VALUES (?,4,'Old request',4,'pending')""", (uid,))
        queue = "/admin/reports"
        self.assertNotIn(b"Old report", staff.get(queue).data)
        self.assertNotIn(b"Old decision", staff.get(queue + "?tab=hidden").data)
        self.assertEqual(staff.get("/admin/notifications/count").json["reports"], 0)
        self.assertEqual(owner_admin.get("/admin/notifications/count").json["pending_bans"], 0)
        self.assertEqual(self.post(owner_admin, queue + "/permanent/2", action="approve").status_code, 409)
        for path in (queue + "/1", queue + "/hidden/1"):
            self.assertEqual(self.post(staff, path + "/ban", stage=1).status_code, 403)
            self.assertEqual(self.post(staff, path, action="delete").status_code, 403)
        self.assertEqual(self.post(staff, queue + "/1", action="hide").status_code, 403)
        self.assertEqual(self.post(owner_admin, queue + "/hidden/1", action="restore").status_code, 303)
        self.assertIn(b"Owner reply", owner.get("/community").data)
        self.assertEqual(self.post(owner, "/community/1/comments/2/report", reason="Off topic").status_code, 303)
        self.assertEqual(self.post(staff, queue + "/2", action="delete").status_code, 303)
        self.assertIn(b"Owner post", reader.get("/community").data)
        self.assertEqual(self.post(owner, "/community/2/comments/1/delete").status_code, 303)
        self.assertEqual(self.post(owner, "/community/1/delete").status_code, 303)

    def test_community_ban_escalation(self):
        from datetime import datetime, timedelta
        author, reader = self.member("author"), self.member("reader")
        staff, owner = self.moderator("staff"), self.moderator("owner", "SUPER_ADMIN")
        queue, inbox = "/admin/reports", "/admin/notifications"
        photo = io.BytesIO()
        Image.new("RGB", (20, 20), "red").save(photo, "PNG")
        photo.seek(0)
        self.post(reader, "/community/publish", photos=(photo, "photo.png"))
        media = re.search(rb'src="(/community/photos/[^"]+)"', reader.get("/community").data)[1].decode()
        self.post(author, "/community/1/comment", body="First incident")
        self.post(reader, "/community/1/comments/1/report", reason="Abuse")
        for i in range(2, 6):
            self.post(author, "/community/publish", body=f"Post {i}")
            self.post(reader, f"/community/{i}/report", reason="Abuse")
        self.assertEqual(self.post(reader, queue + "/1/ban", stage=1).status_code, 403)
        self.assertEqual(self.post(staff, queue + "/1/ban", stage=4).status_code, 409)
        start = datetime(2028, 1, 23, 12, 0)
        with patch("backend.community_bans.now_utc", return_value=start) as clock:
            for stage, end in enumerate([datetime(2028, 1, 24, 12), datetime(2028, 1, 31, 12),
                                         datetime(2028, 2, 29, 12)], 1):
                path = f"{queue}/{stage}/ban"
                self.assertIn(f'action="{path}"'.encode(), staff.get(queue).data)
                self.assertEqual(self.post(staff, path, stage=stage).status_code, 303)
                self.assertEqual(self.post(owner, path, stage=stage).status_code, 409)
                self.assertEqual(self.post(staff, f"{queue}/{stage+1}/ban", stage=stage+1).status_code, 409)
                notice = author.get("/community")
                self.assertEqual(notice.status_code, 403)
                self.assertIn(f"{end} UTC".encode(), notice.data)
                self.assertIn(f"{end} UTC".encode(), author.get("/notifications").data)
                self.assertEqual(reader.get("/community").status_code, 200)
                for url in (DASHBOARD, "/profile", MARKET):
                    self.assertEqual(author.get(url).status_code, 200)
                for url in (media, "/community/1", "/community/rules"):
                    self.assertEqual(author.get(url).status_code, 403)
                for url in ("publish", "1/react", "1/comment", "1/report", "2/delete"):
                    self.assertEqual(self.post(author, "/community/" + url).status_code, 403)
                clock.return_value = end - timedelta(seconds=1)
                self.assertEqual(author.get("/community").status_code, 403)
                clock.return_value = end
                self.assertEqual(author.get("/community").status_code, 200)
                self.assertEqual(self.post(owner, path, stage=stage+1).status_code, 409)
            self.assertIn(b"Request permanent ban", staff.get(queue).data)
            for idx, action in [(4, "decline"), (5, "approve")]:
                self.assertEqual(self.post(staff, f"{queue}/{idx}/ban", stage=4).status_code, 303)
                self.assertEqual(author.get("/community").status_code, 200)
                self.assertNotIn(b"permanently banned", author.get("/notifications").data)
                self.assertEqual(owner.get(inbox + "/count").json["pending_bans"], 1)
                self.assertNotIn(b"Approve permanent ban", staff.get(inbox).data)
                review = f"{queue}/permanent/{idx}"
                self.assertIn(review.encode(), owner.get(inbox).data)
                self.assertEqual(self.post(staff, review, action="approve").status_code, 403)
                self.assertEqual(self.post(owner, review, action=action).status_code, 303)
                self.assertEqual(self.post(owner, review, action="approve").status_code, 409)
                self.assertEqual(owner.get(inbox + "/count").json["pending_bans"], 0)
            self.post(staff, queue + "/5", action="delete")
            clock.return_value = datetime(2040, 1, 1)
            self.assertIn(b"permanently banned", author.get("/community").data)
            self.assertIn(b"permanently banned", author.get("/notifications").data)
            self.assertEqual(author.get(DASHBOARD).status_code, 200)

    def test_community_rules_and_moderation(self):
        author = self.member("author")
        viewer = self.student("reader")
        picture = io.BytesIO()
        Image.new("RGB", (16, 16), "blue").save(picture, "PNG")
        picture.seek(0)
        self.post(author, "/community/publish", body="Campus news", photos=(picture, "photo.png"))
        photo = re.search(rb'src="(/community/photos/[^"]+)"', author.get("/community").data)[1].decode()
        path = "/community/1"
        rules = "/community/rules"
        self.assertEqual(viewer.get("/community").location, rules)
        self.assertIn(b"Community rules", viewer.get(rules).data)
        self.assertEqual(viewer.get(path).location, rules + "?post_id=1")
        self.assertEqual(viewer.get(photo).status_code, 403)
        self.assertEqual(self.post(viewer, path + "/react", reaction="like").status_code, 403)
        self.assertEqual(self.post(viewer, rules).status_code, 400)
        self.assertEqual(self.post(viewer, rules + "?post_id=1", accept="yes").location, path)
        self.assertIn(b"Campus news", viewer.get("/community").data)
        self.assertEqual(viewer.get(photo).status_code, 200)
        self.post(viewer, path + "/comment", body="Off topic")
        queue = "/admin/reports"
        self.assertEqual(viewer.get(queue).status_code, 403)
        self.assertEqual(self.post(viewer, queue + "/1", action="delete").status_code, 403)
        staff, other = self.moderator("staff"), self.moderator("other")
        inbox = "/admin/notifications"
        baseline = staff.get(inbox + "/count").json["admin_unread"]
        self.assertEqual(self.post(viewer, path + "/report", reason=" ").status_code, 400)
        self.assertEqual(self.post(viewer, path + "/comments/44/report", reason="missing").status_code, 404)
        self.assertIn("sent", self.post(viewer, path + "/report", reason="Spam").location)
        self.assertIn("pending", self.post(viewer, path + "/report", reason="Spam").location)
        self.post(author, path + "/comments/1/report", reason="Insult")
        for admin in (staff, other):
            self.assertEqual(admin.get(inbox + "/count").json["admin_unread"], baseline + 2)
            self.assertIn(b"Review reports", admin.get(inbox).data)
            review = admin.get(queue).data
            self.assertIn(b"Insult", review)
            self.assertIn(b'action="/admin/reports/1"', review)
            self.assertNotIn(b'action="/admin/reports/hidden/', review)
        media = photo.replace("/community/photos", queue + "/media")
        self.assertEqual(viewer.get(media).status_code, 403)
        self.assertEqual(staff.get(media).status_code, 200)
        self.assertEqual(self.post(staff, queue + "/3", action="hide").status_code, 303)
        self.assertNotIn(b"Off topic", viewer.get(path).data)
        self.assertEqual(self.post(other, queue + "/3", action="delete").status_code, 409)
        self.assertEqual(self.post(other, queue + "/1", action="hide").status_code, 303)
        self.assertEqual(staff.get(inbox + "/count").json["reports"], 0)
        self.assertNotIn(b"Campus news", author.get("/community").data)
        self.assertEqual(viewer.get(path).status_code, 404)
        self.assertEqual(viewer.get(photo).status_code, 404)
        self.assertEqual(self.post(viewer, path + "/comment", body="test").status_code, 404)
        hidden = staff.get(queue + "?tab=hidden").data
        self.assertIn(b"Restore", hidden)
        self.assertIn(b'action="/admin/reports/hidden/2"', hidden)
        self.assertEqual(self.post(staff, queue + "/hidden/2", action="restore").status_code, 303)
        self.assertEqual(viewer.get(photo).status_code, 200)
        self.assertEqual(self.post(other, queue + "/hidden/1", action="delete").status_code, 303)
        self.assertNotIn(b"Off topic", viewer.get(path).data)
        self.post(viewer, path + "/report", reason="Spam")
        self.assertEqual(self.post(staff, queue + "/4", action="dismiss").status_code, 303)
        self.assertEqual(viewer.get(path).status_code, 200)
        self.post(author, path + "/report", reason="Remove")
        self.assertEqual(self.post(staff, queue + "/5", action="delete").status_code, 303)
        self.assertEqual(viewer.get(path).status_code, 404)
        self.assertEqual(staff.get(media).status_code, 404)

    def test_community_conversation_and_ownership(self):
        alice, bob = self.member("alice"), self.member("bob")
        self.assertIn(b"/community", alice.get(DASHBOARD).data)
        self.assertEqual(self.post(alice, "/community/publish", body="Hello <script>campus</script>").status_code, 303)
        self.assertIn(b"Hello &lt;script&gt;", bob.get("/community").data)
        self.assertNotIn(b"alice@example.com", bob.get("/community").data)
        path = "/community/1"
        self.assertEqual(bob.post(path + "/react", data={"reaction": "love"}).status_code, 403)
        self.assertEqual(self.post(bob, path + "/react", reaction="unknown").status_code, 400)
        for reaction, expected in [("love", ["love"]), ("wow", ["wow"]), ("wow", []), ("like", ["like"])]:
            self.assertEqual(self.post(bob, path + "/react", reaction=reaction).status_code, 303)
            with self.app.app_context():
                self.assertEqual([r[0] for r in db().execute("SELECT reaction FROM feed_reactions")], expected)
        self.assertEqual(alice.get("/notifications").data.count(b"Someone reacted"), 1)
        self.assertEqual(self.post(bob, path + "/comment", body="  ").status_code, 400)
        self.assertEqual(self.post(bob, path + "/comment", body="Hi Alice!").status_code, 303)
        self.assertIn(b"Hi Alice!", alice.get(path).data)
        self.assertIn(b'href="/community/1"', alice.get("/notifications").data)
        self.assertEqual(self.post(bob, path + "/delete").status_code, 403)
        delete = path + "/comments/1/delete"
        self.assertEqual(self.post(alice, delete).status_code, 404)
        self.assertEqual(self.post(bob, delete).status_code, 303)
        self.assertNotIn(b"Hi Alice!", alice.get(path).data)
        self.assertEqual(self.post(alice, path + "/delete").status_code, 303)
        self.assertEqual(bob.get(path).status_code, 404)
        self.assertNotIn(b"Someone reacted", alice.get("/notifications").data)

    def test_community_photos_require_login(self):
        client = self.member("photos")
        guest = self.app.test_client()
        self.assertEqual(guest.get("/community").location, "/login")
        publish = "/community/publish"
        self.assertEqual(self.post(client, publish, body=" ").status_code, 400)
        self.assertEqual(self.post(client, publish, photos=(io.BytesIO(b"invalid"), "bad.jpg")).status_code, 400)
        def photo():
            stream = io.BytesIO()
            Image.new("RGB", (40, 60), "blue").save(stream, "PNG")
            stream.seek(0)
            return stream, "photo.png"
        self.assertEqual(self.post(client, publish, photos=[photo() for _ in range(4)]).status_code, 400)
        self.assertEqual(self.post(client, publish, photos=[photo(), photo()]).status_code, 303)
        links = re.findall(rb'src="(/community/photos/[^"]+)"', client.get("/community").data)
        self.assertEqual(len(links), 2)
        url = links[0].decode()
        self.assertEqual(guest.get(url).location, "/login")
        self.assertEqual(client.get(url).mimetype, "image/jpeg")
        self.post(client, "/community/1/delete")
        self.assertEqual(client.get(url).status_code, 404)

    def test_community_video_validation_playback_and_deletion(self):
        client, viewer = self.member("author"), self.member("viewer")
        publish = "/community/publish"

        def box(tag, content):
            return (len(content) + 8).to_bytes(4, "big") + tag + content

        handler = box(b"hdlr", bytes(8) + b"vide" + bytes(12))
        clip = (box(b"ftyp", b"isom" + bytes(4)) + box(b"moov", box(b"trak", box(b"mdia", handler)))
                + box(b"mdat", bytes(64)))

        def upload(data=clip):
            return io.BytesIO(data), "clip.mp4"

        for invalid in [b"invalid", clip[:-1], clip.replace(b"vide", b"soun")]:
            self.assertEqual(self.post(client, publish, video=upload(invalid)).status_code, 400)
        self.assertEqual(self.post(client, publish, video=[upload(), upload()]).status_code, 400)
        with patch("backend.social.VIDEO_MB", 0):
            self.assertEqual(self.post(client, publish, video=upload()).status_code, 400)
        self.assertEqual(self.post(client, publish, video=upload()).status_code, 303)
        page = viewer.get("/community")
        url = re.search(rb'src="(/community/videos/[^"]+)"', page.data)[1].decode()
        self.assertEqual(self.app.test_client().get(url).location, "/login")
        self.assertEqual(viewer.get(url).data, clip)
        self.assertEqual(viewer.head(url).content_length, len(clip))
        part = viewer.get(url, headers={"Range": "bytes=4-7"})
        self.assertEqual((part.status_code, part.mimetype, part.data), (206, "video/mp4", b"ftyp"))
        self.assertEqual(part.headers["Content-Range"], f"bytes 4-7/{len(clip)}")
        self.assertEqual(viewer.get(url, headers={"Range": "bytes=9999-"}).status_code, 416)
        self.post(client, "/community/1/delete")
        self.assertEqual(viewer.get(url).status_code, 404)

    def test_language_preference_and_form_values(self):
        guest = self.app.test_client()
        self.assertIn(b'<html lang="en">', guest.get("/").data)
        self.assertIn("Votre campus.".encode(), guest.get("/?lang=fr").data)
        self.assertIn("Mot de passe oublié".encode(), guest.get("/login").data)
        self.assertIn("Prénom".encode(), guest.get("/register?lang=invalid").data)
        self.assertIn(b"Log in", guest.get("/login?lang=en").data)
        client = self.student("alice")
        page = client.get(DASHBOARD + "?lang=fr").get_data(as_text=True)
        self.assertIn('<html lang="fr">', page)
        self.assertIn('Payer avec mon portefeuille', page)
        self.assertIn('<option value="Class">Cours</option>', page)
        self.assertIn('<option value="expense">Dépense</option>', page)
        self.assertIn('<option value="Books">Livres</option>', client.get(MARKET + "?tab=publish").get_data(as_text=True))
        self.assertIn(b'My profile', client.get('/profile?lang=en').data)

    def test_exam_period_deletes_only_selected_exam_dates(self):
        client = self.student("range")
        url = "/schedule/events"
        for date_key in ("2027-01-04", "2027-01-05", "2027-01-06", "2027-01-07"):
            lesson = dict(type="Class", date=date_key, subject="Lab", time="08:00")
            self.post(client, url, payload=json.dumps(dict(action="personal", events=[lesson])))
        exam = dict(subject="Math", dayOffset=0, group="A", time="09:00", end="10:00")
        batch = dict(action="import", kind="Exam", label="Tests", group="A",
                     events=[exam, dict(exam, subject="Oral", time="13:00", end="14:00"),
                             dict(exam, subject="Physics", dayOffset=2)])

        def save(last):
            period = dict(first="2027-01-04", last=last)
            return self.post(client, url, payload=json.dumps(dict(batch, examRange=period)))

        self.assertEqual(save("2027-01-03").status_code, 400)
        self.assertEqual(save("2027-01-05").status_code, 400)
        self.assertEqual(len(client.get(url).json["events"]), 4)
        self.assertEqual(save("2027-01-07").json["slots"], 3)
        self.assertEqual([(e["date"], e["subject"]) for e in client.get(url).json["events"]], [
            ("2027-01-04", "Math"), ("2027-01-04", "Oral"), ("2027-01-05", "Lab"),
            ("2027-01-06", "Physics"), ("2027-01-07", "Lab"),
        ])

    def test_exam_day_priority_in_both_import_orders(self):
        client = self.student("exams")
        url = "/schedule/events"
        entry = dict(subject="Lab", group="A", weekday=0, time="08:00", end="09:00", interval=1)
        batch = dict(action="import", kind="Class", label="Term", group="A",
                     first="2027-01-04", last="2027-01-18", events=[entry])

        def save(**changes):
            return self.post(client, url, payload=json.dumps({**batch, **changes}))

        self.assertEqual(save().json["slots"], 3)
        exam = dict(entry, date="2027-01-11", time="15:00", end="16:00", subject="Final")
        self.assertEqual(save(kind="Exam", events=[exam, dict(exam, end="12:00")]).status_code, 400)
        self.assertEqual(len(client.get(url).json["events"]), 3)
        self.assertEqual(save(kind="Exam", events=[exam, dict(exam, subject="Oral")]).json["slots"], 2)
        self.assertEqual(save(events=[dict(entry, subject="Lecture")]).json,
                         {"count": 1, "slots": 2, "skipped": 1})
        events = client.get(url).json["events"]
        self.assertEqual([e["type"] for e in events], ["Class"]*2 + ["Exam"]*2 + ["Class"]*2)
        for e in events[2:4]:
            self.post(client, url, payload=json.dumps(dict(action="delete", id=e["id"])))
        self.assertEqual(len(client.get(url).json["events"]), 4)

    def test_exam_moves_manual_classes_legacy_and_upgrade(self):
        client, other = self.student("first"), self.student("second")
        url = "/schedule/events"
        lesson = dict(subject="Lab", type="Class", date="2027-01-04", time="08:00")
        exam = dict(subject="Final", type="Exam", date="2027-01-05", time="17:00")

        def save(user, *items, action="personal", **changes):
            return self.post(user, url, payload=json.dumps(dict(action=action, events=items, **changes)))

        self.assertEqual(save(other, lesson).json["count"], 1)
        self.assertEqual(save(client, lesson, dict(lesson, date=exam["date"]), exam,
                              action="migrate").json["count"], 2)
        self.assertEqual(save(client, dict(lesson, time="11:00")).status_code, 200)
        event = client.get(url).json["events"][-1]
        self.assertEqual(save(client, action="edit", id=event["id"],
                              event=dict(exam, date=lesson["date"])).status_code, 200)
        self.assertEqual(save(client, lesson).status_code, 400)
        self.assertEqual([e["type"] for e in client.get(url).json["events"]], ["Exam"])
        with self.app.app_context():
            with db() as conn:
                # Simulate an older database containing a same-day conflict.
                conn.execute("""INSERT INTO calendar_events(user_id,day,start,finish,subject,kind,details)
                                SELECT user_id,day,'10:00','','Old','Class','{}'
                                FROM calendar_events WHERE kind='Exam'""")
            init_db()
            init_db()
            self.assertEqual(db().execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0], 2)
        self.assertEqual(other.get(url).json["events"][0]["type"], "Class")
        self.assertEqual(client.get(url).json["events"][0]["type"], "Exam")

    def test_breaks_preserve_rotation_and_all_holiday_replacement(self):
        client = self.student("holiday")
        url = "/schedule/events"
        entry = dict(subject="Lab", group="A", weekday=4, time="09:00", end="10:00",
                     interval=2, phase=1)
        batch = dict(action="import", kind="Class", group="A", label="Winter",
                     first="2026-12-07", last="2027-01-22", events=[entry])

        def save(**changes):
            return self.post(client, url, payload=json.dumps({**batch, **changes}))

        self.assertEqual(save().json, {"count": 1, "slots": 3, "skipped": 1})
        before = client.get(url).json
        self.assertEqual([e["date"] for e in before["events"]],
                         ["2026-12-11", "2027-01-08", "2027-01-22"])
        week = dict(first="2026-12-28", last="2027-01-03")
        self.assertEqual(save(**week).json, {"count": 0, "slots": 0, "skipped": 1})
        self.assertEqual(save(**week, replace=before["batches"][0]["id"]).status_code, 400)
        self.assertEqual(client.get(url).json, before)
        self.assertEqual(save(kind="Exam", events=[dict(entry, date="2027-01-01")]).json["slots"], 1)
        self.assertEqual(len(client.get(url).json["events"]), 4)

    def test_closures_in_existing_personal_and_migrated_schedules(self):
        client = self.student("winter")
        url = "/schedule/events"
        item = dict(subject="Lab", time="09:00", date="2026-12-27", type="Class")

        def save(**data):
            return self.post(client, url, payload=json.dumps(data))

        self.assertEqual(save(action="personal", events=[item]).status_code, 400)
        self.assertEqual(save(action="migrate", events=[item, dict(item, type="Exam"),
                              dict(item, date="2026-12-28")]).json["count"], 2)
        event = client.get(url).json["events"][1]
        self.assertEqual(save(action="edit", id=event["id"], event=item).status_code, 400)
        with self.app.app_context(), db() as connection:
            connection.execute("UPDATE calendar_events SET day=? WHERE id=?", (item["date"], event["id"]))
        self.assertEqual([e["type"] for e in client.get(url).json["events"]], ["Exam"])
        with self.app.app_context():
            self.assertEqual(db().execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0], 2)

    def test_delete_confirmed_timetable_only(self):
        alice, bob = self.student("alice"), self.student("bob")
        url = "/schedule/events"

        def submit(**fields):
            return self.post(alice, url, payload=json.dumps(fields))

        entry = dict(subject="Math", time="08:30", end="10:00", group="A", weekday=0, interval=1)
        submit(action="import", kind="Class", group="A", label="Term", first="2026-11-02",
               last="2026-11-09", events=[entry])
        submit(action="import", kind="Exam", group="A", label="Finals",
               events=[dict(entry, subject="Exam", date="2026-11-12")])
        submit(action="personal", events=[dict(entry, subject="Personal", type="Class", date="2026-11-10")])
        before = alice.get(url).json
        exams, term = before["batches"]
        self.assertEqual(term["entries"], 2)
        fields = dict(action="delete_timetable", id=term["id"], entries=2, confirmed=True)
        self.assertEqual(alice.post(url, data={"payload": json.dumps(fields)}).status_code, 403)
        self.assertEqual(self.post(bob, url, payload=json.dumps(fields)).status_code, 404)
        self.assertEqual(submit(**dict(fields, confirmed=False)).status_code, 400)
        self.assertEqual(submit(**dict(fields, entries=1)).status_code, 409)
        self.assertEqual(alice.get(url).json, before)
        self.assertEqual(submit(**fields).json, {"count": 2})
        remaining = alice.get(url).json
        self.assertEqual(remaining["batches"], [exams])
        self.assertEqual([item["subject"] for item in remaining["events"]], ["Personal", "Exam"])
        self.assertEqual(submit(**fields).status_code, 404)
        self.assertEqual(submit(**dict(fields, id=exams["id"], entries=1)).status_code, 200)
        self.assertEqual(alice.get(url).json["batches"], [])

    def test_timetable_recurrence_ownership_and_atomic_replacement(self):
        alice = self.student("alice")
        bob = self.student("bob")
        url = "/schedule/events"
        token = self.token(alice)

        def submit(**data):
            return self.post(alice, url, token, payload=json.dumps(data))

        entry = dict(subject="Contrôle", time="08:30", end="10:00", group="Engineering",
                     weekday=0, room="Lab 2", interval=2, phase=2, subgroup="A1/A2")
        batch = dict(action="import", kind="Class", label="Autumn", group="Engineering", subgroup="A1",
                     first="2026-11-02", last="2026-11-30", events=[entry])
        self.assertEqual(submit(**batch).json["slots"], 2)
        self.assertEqual(submit(**batch).json["slots"], 0)
        data = alice.get(url).json
        self.assertEqual([row["date"] for row in data["events"]], ["2026-11-09", "2026-11-23"])
        self.assertEqual(bob.get(url).json["events"], [])
        event = data["events"][0]
        self.assertEqual(self.post(bob, url, payload=json.dumps(dict(action="delete", id=event["id"]))).status_code, 404)
        self.assertEqual(submit(action="edit", id=event["id"], event=dict(event, room="B")).status_code, 200)
        self.assertEqual([row["room"] for row in alice.get(url).json["events"]], ["B", "Lab 2"])
        self.assertEqual(submit(action="edit", id=event["id"], series=True, event=dict(event, room="C")).status_code, 200)
        self.assertEqual([row["room"] for row in alice.get(url).json["events"]], ["C", "C"])
        batch["replace"] = data["batches"][0]["id"]
        batch["events"].append(dict(entry, subgroup="A2"))
        self.assertEqual(submit(**batch).status_code, 400)
        self.assertEqual(len(alice.get(url).json["events"]), 2)
        batch["events"] = [dict(entry, interval=1)]
        self.assertEqual(submit(**batch).json["slots"], 5)
        exam = dict(entry, date="2026-11-03", subject="Exam")
        self.assertEqual(submit(**dict(batch, replace=0, kind="Exam", events=[exam])).json["slots"], 1)
        event = alice.get(url).json["events"][0]
        self.assertEqual(submit(action="delete", id=event["id"], series=True).status_code, 200)
        remaining = alice.get(url).json["events"]
        self.assertEqual(len(remaining), 1)
        self.assertIsNone(remaining[0]["series"])
        self.assertEqual(remaining[0]["date"], "2026-11-03")
        self.assertEqual(alice.post(url).status_code, 403)
        self.assertEqual(self.post(alice, "/schedule/analyze", token, kind="Exam",
                                   file=(io.BytesIO(b"invalid"), "bad.txt")).status_code, 400)

    @patch("backend.wallet.campus_today", return_value=date(2026, 1, 4))
    def test_wallet_history(self, _today):
        alice = self.student("alice")
        bob = self.student("bob")
        url = "/wallet/transactions"
        token = self.token(alice)
        dates = ["2025-12-28", "2025-12-29", "2025-12-31", "2026-01-01"] + ["2026-01-04"] * 7
        records = [dict(description=f"Entry {i}", amount=1, type="income", date=day)
                   for i, day in enumerate(dates)]
        records.insert(0, dict(description="Old", amount=2, type="expense"))
        for _ in range(2):
            response = self.post(alice, "/wallet/import", token, wallet=json.dumps(dict(balance=20, transactions=records)))
            self.assertEqual(response.status_code, 204)
        expected = dict(balance=20000, expenses=2000, recharges=11000, count=12)
        for period, count in [("today", 7), ("week", 10), ("month", 8), ("previous", 3),
                              ("custom&from=2025-12-31&to=2026-01-01", 2),
                              ("custom&from=2024-02-29&to=2024-02-29", 0), ("all", 12)]:
            result = alice.get(f"{url}?period={period}").get_json()
            self.assertEqual(result["summary"], expected)
            self.assertEqual(result["total"], count)
            self.assertEqual(len(result["transactions"]), min(5, count))
        result = alice.get(f"{url}?period=today&page=2").get_json()
        self.assertEqual([row["description"] for row in result["transactions"]], ["Entry 5", "Entry 4"])
        self.assertEqual(alice.get(f"{url}?page=999").get_json()["transactions"][-1]["description"], "Old")
        self.assertEqual(bob.get(url + "?user_id=1").get_json()["total"], 0)
        self.assertEqual(alice.get(url + "?period=custom&from=2026-02-30&to=2026-04-01").status_code, 400)
        self.assertEqual(alice.get(url + "?period=custom&from=2026-02-01&to=2026-01-01").status_code, 400)
        self.assertEqual(alice.post(url).status_code, 403)
        fields = dict(description="Lunch", type="expense", amount="3.125", request_id=str(uuid4()))
        self.assertEqual(self.post(bob, url, **fields).status_code, 409)
        for _ in range(2):
            self.assertEqual(self.post(alice, url, token, **fields).status_code, 204)
        updated = alice.get(url).get_json()
        self.assertEqual(updated["summary"]["balance"], 16875)
        self.assertEqual(updated["transactions"][0]["description"], "Lunch")
        filtered = alice.get(f"{url}?min_amount=2000&max_amount=3125").get_json()
        self.assertEqual(filtered["max_millimes"], 3125)
        self.assertEqual(filtered["summary"], updated["summary"])
        self.assertEqual([row["description"] for row in filtered["transactions"]], ["Lunch", "Old"])
        exact = alice.get(f"{url}?period=today&min_amount=1000&max_amount=1000&page=2").get_json()
        self.assertEqual((exact["total"], len(exact["transactions"])), (7, 2))
        self.assertEqual(bob.get(url).get_json()["max_millimes"], 0)
        for bounds in ["min_amount=1", "min_amount=-1&max_amount=2", "min_amount=2&max_amount=1"]:
            self.assertEqual(alice.get(f"{url}?{bounds}").status_code, 400)

    @patch("backend.wallet.campus_today", return_value=date(2026, 1, 4))
    def test_demo_card(self, today):
        alice = self.student("alice")
        bob = self.student("bob")
        url = "/wallet/demo-card"
        register = url + "/register"
        history = "/wallet/transactions"
        self.assertEqual(alice.get(url).get_json()["cards"], [])
        fields = dict(card_id=1, revision=0, balance=0, amount=500, confirm="yes")
        self.assertEqual(self.post(alice, url, **fields).status_code, 409)
        card = dict(demo_number="DEMO-12345678", alias="Alex Campus", expiry="2028-01", revision=0)
        self.assertEqual(alice.post(register, data=card).status_code, 403)
        for invalid in [dict(demo_number="1234567890123456"), dict(alias="123"), dict(expiry="2025-12"),
                        dict(expiry="2027-13")]:
            self.assertEqual(self.post(alice, register, **(card | invalid)).status_code, 400)
        self.assertEqual(self.post(alice, register, **card).status_code, 204)
        card["id"] = alice.get(url).get_json()["cards"][0]["id"]
        fields["card_id"] = card["id"]
        self.assertEqual(alice.get(url).get_json()["cards"], [dict(card, revision=1)])
        self.assertEqual(bob.get(url).get_json()["cards"], [])
        fields["revision"] = 1
        self.assertEqual(alice.post(url, data=fields).status_code, 403)
        self.assertEqual(self.post(alice, url, **dict(fields, confirm="no")).status_code, 400)
        for amount in [0, -5, "0.5", 501]:
            self.assertEqual(self.post(alice, url, **dict(fields, amount=amount)).status_code, 400)
        for i in range(3):
            fields.update(revision=i + 1, balance=i * 500000)
            self.assertEqual(self.post(alice, url, **fields).status_code, 204)
            self.assertEqual(self.post(alice, url, **fields).status_code, 409)
        with self.app.app_context():
            with db() as connection:
                connection.execute("UPDATE wallet_transactions SET description = ? WHERE id = 1", ("Virtual card top-up",))
        result = alice.get(history).get_json()
        self.assertEqual(result["summary"]["recharges"], 1500000)
        self.assertEqual([row["description"] for row in result["transactions"]], ["Card top-up"] * 3)
        self.assertEqual(self.post(alice, history + "/clear", confirm="delete", count=3).status_code, 204)
        self.assertEqual(alice.get(url).get_json()["cards"], [dict(card, revision=4)])
        today.return_value = date(2028, 2, 1)
        self.assertEqual(self.post(alice, url, **dict(fields, revision=4, balance=1500000)).status_code, 409)
        replacement = dict(card, revision=4, expiry="2030-02", alias="Sam Campus")
        self.assertEqual(self.post(alice, register, card_id=card["id"], **replacement).status_code, 204)
        self.assertEqual(alice.get(url).get_json()["cards"], [dict(replacement, revision=5)])

    def test_saved_card_management(self):
        alice, bob = self.student("alice"), self.student("bob")
        url = "/wallet/demo-card"
        register, delete = url + "/register", url + "/delete"
        card = dict(demo_number="DEMO-12345678", alias="Alex Campus", expiry=f"{date.today().year + 2}-12")
        self.assertEqual(self.post(alice, register, **card).status_code, 204)
        self.assertEqual(self.post(alice, register, **card).status_code, 409)
        self.assertEqual(self.post(bob, register, **card).status_code, 204)
        self.assertEqual(self.post(alice, register, **dict(card, demo_number="DEMO-87654321")).status_code, 204)
        second, first = alice.get(url).get_json()["cards"]
        target = dict(card_id=first["id"], revision=1)
        self.assertEqual(self.post(bob, url, **target, balance=0, amount=25, confirm="yes").status_code, 409)
        self.assertEqual(self.post(alice, url, **target, balance=0, amount=25, confirm="yes").status_code, 204)
        history = alice.get("/wallet/transactions").get_json()
        self.assertEqual(self.post(alice, delete, **target, confirm="delete").status_code, 409)
        target["revision"] = 2
        self.assertEqual(self.post(alice, delete, **target).status_code, 400)
        target["confirm"] = "delete"
        self.assertEqual(alice.post(delete, data=target).status_code, 403)
        self.assertEqual(self.post(bob, delete, **target).status_code, 409)
        self.assertEqual(self.post(alice, delete, **target).status_code, 204)
        self.assertEqual(alice.get(url).get_json()["cards"], [second])
        self.assertEqual(self.post(alice, delete, card_id=second["id"], revision=1, confirm="delete").status_code, 204)
        self.assertEqual(alice.get(url).get_json()["cards"], [])
        self.assertEqual(len(bob.get(url).get_json()["cards"]), 1)
        self.assertEqual(alice.get("/wallet/transactions").get_json(), history)

    def test_existing_card_upgrade(self):
        alice = self.student("alice")
        with self.app.app_context():
            with db() as connection:
                connection.execute("""CREATE TABLE wallet_virtual_cards AS SELECT id AS user_id,
                    'DEMO-12345678' AS demo_number, 'Alex' AS alias, '2030-12' AS expiry, 3 AS revision
                    FROM users WHERE email = ?""", ("alice@example.com",))
            init_db()
            init_db()
        cards = alice.get("/wallet/demo-card").get_json()["cards"]
        self.assertEqual(len(cards), 1)
        self.assertEqual((cards[0]["demo_number"], cards[0]["revision"]), ("DEMO-12345678", 3))

    @patch.dict("sys.modules", {"qrcode": None})
    def test_wallet_without_qr_package(self):
        alice = self.student("alice")
        self.post(alice, "/wallet/transactions", type="income", description="Test", amount=10, request_id=str(uuid4()))
        self.assertEqual(alice.get(DASHBOARD).status_code, 200)
        url = "/wallet/payments"
        self.assertEqual(self.post(alice, url, method="qr", amount=5).status_code, 200)
        self.assertIn(b"vendor/qrcode-2.0.4.js", alice.get(DASHBOARD).data)
        self.assertEqual(self.post(alice, url, method="code", amount=5).status_code, 200)

    def test_wallet_phone_payment(self):
        alice = self.student("alice")
        bob = self.student("bob")
        phone = phone_app(self.app.config["DATABASE"], "localhost").test_client()
        self.assertEqual(phone.get("/pages/dashboard.html").status_code, 404)
        history = "/wallet/transactions"
        start = "/wallet/payments"
        self.assertEqual(self.post(alice, start, method="qr", amount=1).status_code, 409)
        self.post(alice, history, type="income", description="Test", amount=50, request_id=str(uuid4()))
        self.assertEqual(alice.post(start, data=dict(method="qr", amount=1)).status_code, 403)
        qr = self.post(alice, start, method="qr", amount="12.345").get_json()
        self.assertIsNone(qr["code"])
        self.assertEqual(bob.get(qr["status"]).status_code, 404)
        link = qr["link"]
        self.assertIn(b"Do you confirm the payment?", phone.get(link).data)
        self.assertEqual(phone.post(link, data={"action": "confirm"}).status_code, 403)
        token = self.token(phone, link)
        self.assertEqual(alice.get(history).get_json()["summary"]["balance"], 50000)
        for _ in range(2):
            self.assertIn(b"Payment confirmed", self.post(phone, link, token, action="confirm").data)
        self.assertEqual(alice.get(qr["status"]).get_json()["state"], "paid")
        self.assertEqual(alice.get(history).get_json()["summary"]["balance"], 37655)
        code = self.post(alice, start, method="code", amount=10).get_json()
        self.assertRegex(code["code"], r"^\d{4}$")
        link = code["link"]
        self.assertIn(b"Enter your payment code", self.post(phone, link, token, action="confirm").data)
        self.assertIn(b"Incorrect code", self.post(phone, link, token, action="verify", code="wrong").data)
        result = self.post(phone, link, token, action="verify", code=code["code"])
        self.assertIn(b"Do you confirm the payment?", result.data)
        self.assertIn(b"Enter your payment code", self.app.test_client().get(link).data)
        self.assertEqual(alice.get(code["status"]).get_json()["state"], "pending")
        self.assertIn(b"Payment declined", self.post(phone, link, token, action="decline").data)
        self.assertEqual(alice.get(history).get_json()["summary"]["balance"], 37655)

    def test_payment_cancellation_expiry_and_balance_recheck(self):
        alice = self.student("alice")
        phone = self.app.test_client()
        history = "/wallet/transactions"
        self.post(alice, history, type="income", description="Test", amount=50, request_id=str(uuid4()))

        def start(method="qr"):
            return self.post(alice, "/wallet/payments", method=method, amount=40).get_json()

        payment = start()
        token = self.token(phone, payment["link"])
        self.post(alice, payment["status"], action="cancel")
        self.assertIn(b"Payment cancelled", self.post(phone, payment["link"], token, action="confirm").data)
        payment = start("code")
        for _ in range(5):
            self.post(phone, payment["link"], token, action="verify", code="invalid")
        self.assertEqual(alice.get(payment["status"]).get_json()["state"], "cancelled")
        payment = start()
        with self.app.app_context():
            with db() as connection:
                connection.execute("UPDATE wallet_payments SET expires_at = 0")
        self.assertIn(b"Link expired", self.post(phone, payment["link"], token, action="confirm").data)
        payment = start()
        self.post(alice, history, type="expense", description="Book", amount=20, request_id=str(uuid4()))
        self.assertIn(b"Payment declined", self.post(phone, payment["link"], token, action="confirm").data)
        self.assertEqual(alice.get(history).get_json()["summary"]["balance"], 30000)

    def test_clear_wallet_history(self):
        alice = self.student("alice")
        bob = self.student("bob")
        url = "/wallet/transactions"
        clear = url + "/clear"
        records = [dict(description="Lunch", amount=1, type="expense")] * 7
        wallet = json.dumps(dict(balance=20, transactions=records))
        for client in (alice, bob):
            self.assertEqual(self.post(client, "/wallet/import", wallet=wallet).status_code, 204)
        self.assertEqual(alice.post(clear, data={"confirm": "delete", "count": 7}).status_code, 403)
        self.assertEqual(self.post(alice, clear, count=7).status_code, 400)
        self.assertEqual(self.post(alice, clear, confirm="delete", count=6).status_code, 409)
        self.assertEqual(self.post(alice, clear, confirm="delete", count=7).status_code, 204)
        self.post(alice, "/wallet/import", wallet=wallet)
        result = alice.get(url).get_json()
        self.assertEqual(result["transactions"], [])
        self.assertEqual(result["summary"], dict(balance=20000, expenses=0, recharges=0, count=0))
        self.assertEqual(bob.get(url).get_json()["total"], 7)
        self.assertEqual(self.post(alice, url, description="Bus", type="expense", amount=2,
                                   request_id=str(uuid4())).status_code, 204)
        self.assertEqual(self.post(alice, clear, confirm="delete", count=1).status_code, 204)
        self.assertEqual(alice.get(url).get_json()["summary"]["balance"], 18000)

    def proposal(self, client, target, offer, contact=""):
        self.assertEqual(self.post(client, "/marketplace/propose", listing=target,
                                   offer=offer, contact=contact).status_code, 303)
        with self.app.app_context():
            return db().execute("SELECT id FROM proposals WHERE listing_id = ? AND offer_id = ?",
                                (target, offer)).fetchone()["id"]

    def test_exchange_closes_conflicts_and_shares_contacts_only_after_consent(self):
        alice = self.student("alice", "+216 20123456")
        bruno = self.student("bruno", "+216 20987654")
        chris = self.student("chris")
        target = self.listing(alice, "Linear algebra book")
        offer = self.listing(bruno, "Geometry book")
        alternate = self.listing(chris, "History book")
        self.assertIn(b"Linear algebra book", bruno.get(f"{MARKET}?q=algebra").data)
        image_response = bruno.get(f"/marketplace/images/{target}")
        self.assertEqual(image_response.mimetype, "image/jpeg")
        image_response.close()
        self.assertEqual(bruno.post("/marketplace/propose").status_code, 403)
        proposal_id = self.proposal(bruno, target, offer, "phone")
        other = self.proposal(chris, target, alternate)
        self.assertNotIn(b"20987654", alice.get(f"{MARKET}?tab=received").data)
        self.assertEqual(self.post(chris, "/marketplace/decision", proposal=proposal_id,
                                   action="accept", contact="email").status_code, 404)
        self.assertEqual(self.post(alice, "/marketplace/decision", proposal=proposal_id,
                                   action="accept", contact="phone").status_code, 303)
        self.assertEqual(self.post(alice, "/marketplace/decision", proposal=proposal_id,
                                   action="accept", contact="phone").status_code, 409)
        self.assertIn(b"20987654", alice.get(f"{MARKET}?tab=received").data)
        self.assertIn(b"20123456", bruno.get(f"{MARKET}?tab=sent").data)
        self.assertNotIn(b"20123456", chris.get(f"{MARKET}?tab=sent").data)
        self.assertNotIn(b"Linear algebra book", chris.get(MARKET).data)
        self.assertNotIn(b"Geometry book", chris.get(MARKET).data)
        self.assertEqual(chris.get(f"/marketplace/images/{target}").status_code, 404)
        self.assertIn(b"was accepted", bruno.get("/notifications").data)
        with self.app.app_context():
            self.assertEqual(db().execute("SELECT status FROM proposals WHERE id = ?", (other,)).fetchone()[0], "CLOSED")
        self.assertEqual(self.post(bruno, "/marketplace/revoke-contact", proposal=proposal_id,
                                   tab="sent").status_code, 303)
        self.assertNotIn(b"20987654", alice.get(f"{MARKET}?tab=received").data)
        self.assertNotIn(b"20123456", bruno.get(f"{MARKET}?tab=sent").data)

    def test_rejection_and_listing_withdrawal(self):
        alice = self.student("alice")
        bruno = self.student("bruno")
        target = self.listing(alice, "Notebook")
        offer = self.listing(bruno, "Pencil")
        proposal_id = self.proposal(bruno, target, offer, "email")
        self.assertEqual(self.post(alice, "/marketplace/decision", proposal=proposal_id,
                                   action="reject").status_code, 303)
        self.assertIn(b"Notebook", bruno.get(MARKET).data)
        self.assertNotIn(b"bruno@example.com", alice.get(f"{MARKET}?tab=received").data)
        self.assertEqual(self.post(bruno, "/marketplace/withdraw", listing=target).status_code, 404)
        self.assertEqual(self.post(alice, "/marketplace/withdraw", listing=target).status_code, 303)
        self.assertNotIn(b"Notebook", bruno.get(MARKET).data)

    def test_shared_catalogue(self):
        alice, bob = self.student("alice"), self.student("bob")
        data = dict(title="Physics handbook", subject="Mechanics", kind="Study guide", visibility="shared")
        content = b"Chapter 1"
        self.assertEqual(self.post(alice, "/resources", **data, file=(io.BytesIO(content), "notes.txt")).status_code, 303)
        with self.app.app_context():
            resource_id = db().execute("SELECT id FROM academic_resources").fetchone()[0]
        url = f"/resources/{resource_id}"
        catalogue = bob.get("/resources?resource_q=ALICE&category=Study+guide").data
        self.assertIn(b"Physics handbook", catalogue)
        self.assertIn(b"Alice Student", catalogue)
        self.assertNotIn(b"alice@example.com", catalogue)
        self.assertNotIn(b"Make private", catalogue)
        self.assertNotIn(b"Physics handbook", bob.get("/resources?scope=mine").data)
        self.assertNotIn(b"Physics handbook", bob.get("/resources?category=Project").data)
        self.assertEqual(bob.get(url).data, content)
        self.assertNotEqual(self.app.test_client().get(url).status_code, 200)
        self.assertEqual(self.post(bob, url + "/delete").status_code, 404)
        self.assertEqual(self.post(bob, url + "/visibility", visibility="private").status_code, 404)
        self.assertEqual(alice.post(url + "/visibility", data={"visibility": "private"}).status_code, 403)
        self.assertEqual(self.post(alice, url + "/visibility", visibility="private").status_code, 303)
        self.assertEqual(bob.get(url).status_code, 404)
        self.assertNotIn(b"Physics handbook", bob.get("/resources").data)
        self.assertIn(b"Physics handbook", alice.get("/resources?scope=mine").data)
        self.assertEqual(self.post(alice, url + "/visibility", visibility="shared").status_code, 303)
        self.assertEqual(bob.get(url).data, content)
        self.assertEqual(self.post(alice, url + "/delete").status_code, 303)
        self.assertEqual(bob.get(url).status_code, 404)

    def test_pdf_reader_checks_access_on_every_page(self):
        owner, reader = self.student("alice"), self.student("bob")
        pdf = io.BytesIO()
        Image.new("RGB", (120, 180), "red").save(
            pdf, "PDF", save_all=True, append_images=[Image.new("RGB", (120, 180), "blue")])
        original = pdf.getvalue()
        self.assertEqual(self.post(owner, "/resources", title="Lecture", subject="Art", kind="Course",
                                   visibility="shared", file=(io.BytesIO(original), "art.pdf")).status_code, 303)
        with self.app.app_context():
            url = "/resources/" + str(db().execute("SELECT id FROM academic_resources").fetchone()[0])
        for number, channel in [(1, 0), (2, 2)]:
            response = reader.get(f"{url}/preview/{number}")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.mimetype, "image/jpeg")
            self.assertEqual(response.headers["X-Page-Count"], "2")
            self.assertIn("no-store", response.headers["Cache-Control"])
            with Image.open(io.BytesIO(response.data)) as page:
                self.assertGreater(page.getpixel((10, 10))[channel], 240)
        self.assertEqual(reader.get(url + "/preview/3").status_code, 404)
        self.assertEqual(reader.get(url).data, original)
        self.assertEqual(self.post(owner, url + "/visibility", visibility="private").status_code, 303)
        self.assertEqual(reader.get(url + "/preview/2").status_code, 404)
        self.assertEqual(owner.get(url + "/preview/2").status_code, 200)

    def test_document_level_and_catalogue_upgrade(self):
        alice, bob = self.student("alice"), self.student("bob")
        response = self.post(alice, "/resources", title="Optics", subject="Physics", kind="Course",
                             visibility="shared", level="  Licence L2  ", file=(io.BytesIO(b"Notes"), "a.txt"))
        self.assertEqual(response.status_code, 303)
        with self.app.app_context():
            url = "/resources/" + str(db().execute("SELECT id FROM academic_resources").fetchone()[0])
        catalogue = bob.get("/resources?level=l2&format=Text").data
        self.assertIn(b"Licence L2", catalogue)
        self.assertNotIn(b"edit-level", catalogue)
        self.assertNotIn(b"Optics", bob.get("/resources?level=M1").data)
        self.assertEqual(self.post(bob, url + "/level", level="M1").status_code, 404)
        self.assertEqual(alice.post(url + "/level", data={"level": "M1"}).status_code, 403)
        self.assertEqual(self.post(alice, url + "/level", level="x" * 81).status_code, 400)
        self.assertEqual(self.post(alice, url + "/level", level="M1").status_code, 303)
        self.assertIn(b"Optics", alice.get("/resources?scope=mine&level=m1").data)
        self.assertEqual(self.post(alice, url + "/level", level="").status_code, 303)
        self.assertNotIn(b"Optics", bob.get("/resources?level=m1").data)
        with self.app.app_context():
            with db() as connection:
                connection.execute("ALTER TABLE academic_resources DROP COLUMN level")
            init_db()
            init_db()
        self.assertEqual(bob.get(url).data, b"Notes")
        self.assertIn(b"Add level", alice.get("/resources").data)
        self.assertEqual(self.post(alice, url + "/level", level="L3").status_code, 303)
        self.assertIn(b"Optics", bob.get("/resources?level=L3").data)

    def test_personal_favourites_respect_document_visibility(self):
        alice, bob = self.student("alice"), self.student("bob")
        self.assertEqual(self.post(alice, "/resources", title="Orbital mechanics", kind="Course",
                                   subject="Physics", visibility="shared",
                                   file=(io.BytesIO(b"Chapter 1"), "notes.txt")).status_code, 303)
        with self.app.app_context():
            url = "/resources/" + str(db().execute("SELECT id FROM academic_resources").fetchone()[0])
        save = url + "/favourite"
        saved = "/resources?favourites=1"
        self.assertEqual(bob.post(save, data={"saved": "1"}).status_code, 403)
        self.assertEqual(self.post(bob, save, saved="invalid").status_code, 400)
        for _ in range(2):
            self.assertEqual(self.post(bob, save, saved="1").status_code, 204)
        self.assertEqual(bob.get(saved).data.count(b'aria-pressed="true"'), 1)
        self.assertNotIn(b"Orbital mechanics", alice.get(saved).data)
        self.assertEqual(self.post(bob, save, saved="0").status_code, 204)
        self.assertNotIn(b"Orbital mechanics", bob.get(saved).data)
        self.assertEqual(self.post(bob, save, saved="1").status_code, 204)
        self.assertEqual(self.post(alice, url + "/visibility", visibility="private").status_code, 303)
        self.assertNotIn(b"Orbital mechanics", bob.get(saved).data)
        self.assertEqual(self.post(bob, save, saved="1").status_code, 404)
        self.assertEqual(self.post(alice, url + "/delete").status_code, 303)
        with self.app.app_context():
            self.assertIsNone(db().execute("SELECT 1 FROM resource_favourites").fetchone())

    def test_catalogue_formats_and_pagination(self):
        client = self.student("alice")

        def upload(name, content):
            return self.post(client, "/resources", title=name, kind="Other", subject="Theory",
                             visibility="shared", file=(io.BytesIO(content), name)).status_code

        for name in ("fake.docx", "fake.png", "script.html", "installer.exe"):
            self.assertEqual(upload(name, b"invalid"), 400)
        for ext, part in [("pptx", "ppt/presentation.xml"), ("docx", "word/document.xml"), ("xlsx", "xl/workbook.xml")]:
            buffer = io.BytesIO()
            with ZipFile(buffer, "w") as package:
                package.writestr("[Content_Types].xml", "<Types/>")
                package.writestr(part, "<example/>")
            self.assertEqual(upload("sample." + ext, buffer.getvalue()), 303)
        image = io.BytesIO()
        Image.new("RGB", (12, 12)).save(image, "PNG")
        self.assertEqual(upload("figure.png", image.getvalue()), 303)
        for i in range(18):
            self.assertEqual(upload(f"file-{i}.md", b"## Study notes"), 303)
        first = client.get("/resources").data
        self.assertEqual(first.count(b'class="resource-card panel"'), 20)
        self.assertIn(b'aria-current="page">1</span>', first)
        self.assertIn(b'rel="next"', first)
        self.assertNotIn(b"sample.pptx", first)
        second = client.get("/resources?resource_page=2&format=Text&format=Slides&format=Images&format=Documents").data
        self.assertIn(b'aria-current="page">2</span>', second)
        self.assertIn(b'rel="prev"', second)
        self.assertNotIn(b'rel="next"', second)
        self.assertIn(b"format=Text", second)
        self.assertIn(b"format=Slides", second)
        self.assertIn(b"sample.pptx", client.get("/resources?resource_page=2").data)
        self.assertIn(b"sample.pptx", client.get("/resources?resource_q=pptx").data)
        filtered = "/resources?format=Slides&format=Images&format=Text"
        titles = client.get(filtered).data
        self.assertNotIn(b"sample.docx", titles)
        self.assertIn(b"sample.pptx", titles)
        alphabetical = client.get(filtered + "&sort=Title+A–Z").data
        self.assertLess(alphabetical.index(b"figure.png"), alphabetical.index(b"file-0.md"))
        self.assertLess(alphabetical.index(b"file-0.md"), alphabetical.index(b"file-9.md"))
        smallest = client.get(filtered + "&sort=Smallest+first").data
        self.assertLess(smallest.index(b"file-0.md"), smallest.index(b"figure.png"))
        self.assertLess(smallest.index(b"figure.png"), smallest.index(b"sample.pptx"))

    def test_private_pdf_upgrade(self):
        alice, bob = self.student("alice"), self.student("bob")
        with self.app.app_context():
            with db() as connection:
                connection.execute("DROP TABLE resource_favourites")
                connection.execute("DROP TABLE academic_resources")
                connection.execute("""CREATE TABLE academic_resources AS SELECT 42 AS id, id AS owner_id,
                    'Private handout' AS title, 'Math' AS subject, 'Course' AS kind,
                    ? AS content, CURRENT_TIMESTAMP AS created_at FROM users WHERE email=?""",
                    (b"%PDF-1.4\n%%EOF", "alice@example.com"))
            init_db()
            init_db()
        self.assertIn(b"Private handout", alice.get("/resources?scope=mine").data)
        self.assertNotIn(b"Private handout", bob.get("/resources").data)
        self.assertEqual(bob.get("/resources/42").status_code, 404)
        self.assertEqual(alice.get("/resources/42").data, b"%PDF-1.4\n%%EOF")
        self.assertEqual(self.post(alice, "/resources/42/favourite", saved="1").status_code, 204)
        self.assertIn(b"Private handout", alice.get("/resources?scope=mine&favourites=1").data)

    def test_private_resources_and_notification_read_state(self):
        alice = self.student("alice")
        bruno = self.student("bruno")
        invalid = io.BytesIO(b"<html>not a PDF</html>")
        self.assertEqual(self.post(alice, "/resources", title="Notes", subject="History", kind="Course",
                                   file=(invalid, "bad.pdf")).status_code, 400)
        pdf_data = b"%PDF-1.4\n%%EOF\n"
        self.assertEqual(self.post(alice, "/resources", title="Notes", subject="History", kind="Course",
                                   file=(io.BytesIO(pdf_data), "notes.pdf")).status_code, 303)
        self.assertIn(b"Notes", alice.get(DASHBOARD).data)
        self.assertNotIn(b"Notes", bruno.get(DASHBOARD).data)
        with self.app.app_context():
            resource_id = db().execute("SELECT id FROM academic_resources").fetchone()[0]
            notification_id = db().execute("SELECT id FROM notifications").fetchone()[0]
        file = alice.get(f"/resources/{resource_id}")
        self.assertEqual(file.data, pdf_data)
        self.assertIn("attachment", file.headers["Content-Disposition"])
        self.assertEqual(bruno.get(f"/resources/{resource_id}").status_code, 404)
        self.assertEqual(self.post(bruno, f"/resources/{resource_id}/delete").status_code, 404)
        self.assertEqual(self.post(bruno, "/notifications", id=notification_id).status_code, 404)
        self.assertIn(b"Added to your academic library", alice.get("/notifications?state=unread").data)
        self.assertEqual(self.post(alice, "/notifications", id=notification_id).status_code, 303)
        self.assertNotIn(b"Added to your academic library", alice.get("/notifications?state=unread").data)
        self.assertEqual(self.post(alice, "/notifications", id=notification_id).status_code, 303)
        self.assertEqual(self.post(alice, f"/resources/{resource_id}/delete").status_code, 303)
        self.assertEqual(alice.get(f"/resources/{resource_id}").status_code, 404)
        result = self.app.test_cli_runner().invoke(args=["publish-announcement", "Library closes at 17:00"])
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn(b"Library closes at 17:00", bruno.get("/notifications?category=CAMPUS").data)


if __name__ == "__main__":
    unittest.main()
