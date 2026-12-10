"""Several independent users can register, verify their email and log in, through the
real HTTP routes. MongoDB and the SMTP sender are replaced by in-memory fakes."""

import copy
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError

from app.main import app
from app.routes import auth as auth_routes


class FakeUsers:
    """The users collection with its unique email index."""

    def __init__(self):
        self.rows = []

    def find_by_email(self, email):
        email = email.strip().lower()
        return next((copy.deepcopy(u) for u in self.rows if u["email"] == email), None)

    def find_by_id(self, user_id):
        return next((copy.deepcopy(u) for u in self.rows if u["id"] == user_id), None)

    def insert(self, user):
        if any(u["email"] == user["email"] for u in self.rows):
            raise DuplicateKeyError("E11000 duplicate key error: email")
        self.rows.append(copy.deepcopy(user))

    def update_by_id(self, user_id, patch_):
        for row in self.rows:
            if row["id"] == user_id:
                row.update(copy.deepcopy(patch_))
                return copy.deepcopy(row)
        return None


class FakeCodes:
    def __init__(self):
        self.rows = {}

    def find_latest(self, email, purpose):
        return copy.deepcopy(self.rows.get((email, purpose)))

    def upsert(self, record):
        self.rows[(record["email"], record["purpose"])] = copy.deepcopy(record)

    def consume_attempt(self, email, purpose, max_attempts):
        record = self.rows.get((email, purpose))
        if not record or record["attempts"] >= max_attempts:
            return None
        record["attempts"] += 1
        return copy.deepcopy(record)

    def delete(self, email, purpose):
        self.rows.pop((email, purpose), None)


class FakeDb:
    def __init__(self):
        self.users = FakeUsers()
        self.email_verifications = FakeCodes()


class MultipleUsersTests(unittest.TestCase):
    PASSWORD = "Strong-pass-123"

    def setUp(self):
        self.db = FakeDb()
        self.inbox = {}  # email -> list of codes sent
        self.delivery_fails = False
        self.now = datetime.now(timezone.utc)

        def send_code(to, _name, code, purpose):
            if self.delivery_fails:
                raise RuntimeError("Could not deliver the requested authentication email.")
            self.inbox.setdefault(to, []).append((purpose, code))

        for p in (
            patch.object(auth_routes, "db", self.db),
            patch("app.services.security.db", self.db),
            patch("app.routes.users.db", self.db),
            patch.object(auth_routes, "is_smtp_configured", return_value=True),
            patch.object(auth_routes, "send_auth_code_email", side_effect=send_code),
            patch.object(auth_routes, "_utc_now", side_effect=lambda: self.now),
        ):
            p.start()
            self.addCleanup(p.stop)
        auth_routes._login_failures.clear()
        self.client = TestClient(app)

    # --- helpers ---
    def register(self, email, name="Citizen User", password=PASSWORD):
        return self.client.post("/api/auth/register", json={
            "full_name": name, "email": email, "password": password,
            "confirm_password": password, "preferred_language": "Kannada"})

    def code_for(self, email, purpose="email_verification"):
        return [c for p, c in self.inbox[email.lower()] if p == purpose][-1]

    def verify(self, email, code=None):
        return self.client.post("/api/auth/verify-email", json={
            "email": email, "verification_code": code or self.code_for(email)})

    def login(self, email, password=PASSWORD):
        return self.client.post("/api/auth/login", json={"email": email, "password": password})

    def later(self, **delta):
        self.now = self.now + timedelta(**delta)

    # --- the reported problem: many accounts, not just one ---
    def test_several_users_register_verify_and_log_in_independently(self):
        emails = ["first.user@example.com", "Second.User@Gmail.com", "third@example.org"]
        for email in emails:
            self.assertEqual(self.register(email).status_code, 201)
        self.assertEqual(len(self.db.users.rows), 3)
        self.assertEqual(len(set(self.inbox)), 3)  # each got its own code
        tokens = []
        for email in emails:
            self.assertEqual(self.verify(email).status_code, 200)
            response = self.login(email)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["user"]["email"], email.lower())
            tokens.append(response.json()["token"])
        # each token opens that user's own profile
        for email, token in zip(emails, tokens):
            me = self.client.get("/api/users/me", headers={"Authorization": f"Bearer {token}"})
            self.assertEqual(me.status_code, 200, me.text)
            self.assertEqual(me.json()["user"]["email"], email.lower())

    def test_one_users_code_does_not_verify_another(self):
        self.register("a@example.com")
        self.register("b@example.com")
        code_a, code_b = self.code_for("a@example.com"), self.code_for("b@example.com")
        if code_a != code_b:  # random codes: equal only one time in a million
            self.assertEqual(self.verify("b@example.com", code_a).status_code, 400)
        self.assertEqual(self.login("b@example.com").status_code, 403)

    def test_unverified_user_cannot_log_in_and_wrong_password_is_401(self):
        self.register("new@example.com")
        self.assertEqual(self.login("new@example.com").status_code, 403)
        self.verify("new@example.com")
        self.assertEqual(self.login("new@example.com", "wrong-password-1").status_code, 401)
        self.assertEqual(self.login("nobody@example.com").status_code, 401)

    # --- duplicate emails ---
    def test_verified_email_cannot_be_registered_again_in_any_case(self):
        self.register("taken@example.com")
        self.verify("taken@example.com")
        response = self.register("TAKEN@example.com")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(len(self.db.users.rows), 1)
        self.assertEqual(self.login("taken@example.com").status_code, 200)  # untouched

    def test_signup_waiting_for_its_code_is_sent_to_verification(self):
        self.register("waiting@example.com")
        response = self.register("waiting@example.com")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.json()["code"], "email_unverified")

    def test_signup_whose_code_email_failed_can_register_again(self):
        self.delivery_fails = True
        response = self.register("retry@example.com")
        self.assertEqual((response.status_code, response.json()["code"]), (503, "email_delivery_failed"))
        self.delivery_fails = False
        self.assertEqual(self.register("retry@example.com").status_code, 201)  # not stuck
        self.assertEqual(self.verify("retry@example.com").status_code, 200)
        self.assertEqual(len(self.db.users.rows), 1)

    def test_old_abandoned_signup_can_register_again(self):
        self.register("old@example.com", password="Old-password-1")
        self.later(hours=20)  # its code expired long ago
        self.assertEqual(self.register("old@example.com").status_code, 201)
        self.verify("old@example.com")
        self.assertEqual(self.login("old@example.com").status_code, 200)
        self.assertEqual(self.login("old@example.com", "Old-password-1").status_code, 401)

    # --- resend ---
    def test_resend_after_failed_delivery_then_verify(self):
        self.register("resend@example.com")
        self.later(minutes=2)
        self.delivery_fails = True
        response = self.client.post("/api/auth/resend-verification", json={"email": "resend@example.com"})
        self.assertEqual((response.status_code, response.json()["code"]), (503, "email_delivery_failed"))
        self.delivery_fails = False
        response = self.client.post("/api/auth/resend-verification", json={"email": "resend@example.com"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.verify("resend@example.com").status_code, 200)

    def test_resend_is_rate_limited_and_old_code_stops_working(self):
        self.register("limit@example.com")
        first = self.code_for("limit@example.com")
        self.client.post("/api/auth/resend-verification", json={"email": "limit@example.com"})
        self.assertEqual(len(self.inbox["limit@example.com"]), 1)  # within 60s: no new code
        self.later(seconds=61)
        self.client.post("/api/auth/resend-verification", json={"email": "limit@example.com"})
        second = self.code_for("limit@example.com")
        if first != second:
            self.assertEqual(self.verify("limit@example.com", first).status_code, 400)
        self.assertEqual(self.verify("limit@example.com", second).status_code, 200)

    def test_without_email_settings_registration_says_so_and_creates_nothing(self):
        with patch.object(auth_routes, "is_smtp_configured", return_value=False):
            response = self.register("nomail@example.com")
        self.assertEqual((response.status_code, response.json()["code"]), (503, "email_not_configured"))
        self.assertEqual(self.db.users.rows, [])


if __name__ == "__main__":
    unittest.main()
