"""Regression tests for the code-review fixes (one test per fixed bug)."""

import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from app import database
from app.routes import auth as auth_routes
from app.routes.documents import _public, _translated_view
from app.routes.reminders import update_reminder
from app.schemas.auth import LoginRequest
from app.schemas.reminder import UpdateReminderRequest
from app.services.government_source_service import detect_authority_scope_from_text
from app.services.security import get_current_user, sign_jwt


class LocalStoreTestCase(unittest.TestCase):
    """Points the JSON dev store at a temp folder for the test."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        store_dir = Path(self._tmp.name)
        self._patches = [
            patch.object(database, "_LOCAL_STORE_DIR", store_dir),
            patch.object(database, "_LOCAL_STORE_FILE", store_dir / "store.json"),
            patch.object(database, "_mongo_db", None),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self):
        for p in self._patches:
            p.stop()
        self._tmp.cleanup()


class CodeAttemptTests(LocalStoreTestCase):
    def test_parallel_guesses_cannot_exceed_the_limit(self):
        database.db.email_verifications.upsert(
            {"email": "a@example.com", "purpose": "password_reset", "attempts": 0}
        )
        granted = []

        def guess():
            if database.db.email_verifications.consume_attempt(
                "a@example.com", "password_reset", 5
            ):
                granted.append(1)

        threads = [threading.Thread(target=guess) for _ in range(20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len(granted), 5)


class LoginLimitTests(unittest.TestCase):
    def setUp(self):
        auth_routes._login_failures.clear()

    def test_sixth_wrong_password_is_rate_limited(self):
        user = {"id": "u1", "email": "a@example.com", "password_hash": "x"}
        with (
            patch("app.routes.auth.db.users.find_by_email", return_value=user),
            patch("app.routes.auth.verify_secret", return_value=False),
        ):
            for _ in range(5):
                with self.assertRaises(HTTPException) as raised:
                    auth_routes.login(LoginRequest(email="a@example.com", password="bad"))
                self.assertEqual(raised.exception.status_code, 401)
            with self.assertRaises(HTTPException) as raised:
                auth_routes.login(LoginRequest(email="a@example.com", password="bad"))
        self.assertEqual(raised.exception.status_code, 429)


class SignupSquattingTests(unittest.TestCase):
    def test_only_old_unverified_accounts_can_be_replaced(self):
        now = datetime(2026, 6, 24, 12, 0, tzinfo=timezone.utc)
        iso = lambda d: d.isoformat().replace("+00:00", "Z")
        with patch("app.routes.auth._utc_now", return_value=now):
            self.assertTrue(auth_routes._is_stale_unverified(
                {"is_verified": False, "created_at": iso(now - timedelta(hours=1))}
            ))
            self.assertFalse(auth_routes._is_stale_unverified(
                {"is_verified": False, "created_at": iso(now - timedelta(minutes=2))}
            ))
            self.assertFalse(auth_routes._is_stale_unverified(
                {"is_verified": True, "created_at": iso(now - timedelta(days=9))}
            ))


class SessionAfterPasswordChangeTests(unittest.TestCase):
    def test_token_issued_before_password_change_is_rejected(self):
        token = sign_jwt("u1", "a@example.com")
        creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)
        user = {"id": "u1", "email": "a@example.com"}
        with patch("app.services.security.db.users.find_by_id", return_value=user):
            self.assertEqual(get_current_user(creds)["id"], "u1")
        changed = {**user, "password_changed_at": int(time.time()) + 5}
        with patch("app.services.security.db.users.find_by_id", return_value=changed):
            with self.assertRaises(HTTPException) as raised:
                get_current_user(creds)
        self.assertEqual(raised.exception.status_code, 401)


class StateDetectionTests(unittest.TestCase):
    def test_uan_inside_other_words_is_not_a_central_signal(self):
        text = "Loan issuance notice. Government of India."
        result = detect_authority_scope_from_text(text, "Unknown")
        self.assertEqual(result["detectedState"], "Unknown")

    def test_tie_between_states_is_not_karnataka_by_default(self):
        text = "Office at Bengaluru and Chennai"
        self.assertEqual(
            detect_authority_scope_from_text(text, "Unknown")["detectedState"], "Unknown"
        )
        self.assertEqual(
            detect_authority_scope_from_text(text, "Tamil Nadu")["detectedState"],
            "Tamil Nadu",
        )

    def test_reference_number_prefix_still_matches(self):
        result = detect_authority_scope_from_text("Ref RD0012345678", "Unknown")
        self.assertEqual(result["detectedState"], "Karnataka")


class TranslationSourceTests(unittest.TestCase):
    def test_translation_always_starts_from_the_original(self):
        original = {"analysis_id": "a1", "language": "English", "summary": "Pay tax"}
        stored = {
            **original,
            "language": "Tamil",
            "summary": "tamil text",
            "source": original,
            "translations": {"Tamil": {**original, "language": "Tamil"}},
        }
        with patch("app.routes.documents.translate_stored_analysis") as translate:
            translate.return_value = {**original, "language": "Kannada"}
            _translated_view(stored, "Kannada")
        translate.assert_called_once_with(original, "Kannada")
        self.assertEqual(_translated_view(stored, "English"), original)
        self.assertNotIn("source", _public(stored))


class ReminderUpdateTests(unittest.TestCase):
    existing = {
        "id": "r1",
        "user_id": "u1",
        "title": "Pay",
        "deadline_date": "2026-07-01",
        "offset_type": "one_day_before",
        "remind_at": "2026-06-30T03:30:00Z",
        "analysis_id": "a1",
        "source_date_index": 0,
    }

    def _update(self, **fields):
        with patch(
            "app.routes.reminders.db.reminders.find_by_id_for_user",
            return_value=self.existing,
        ), patch("app.routes.reminders.db.reminders.update_for_user") as save:
            update_reminder(
                "r1", UpdateReminderRequest(**fields), current_user={"id": "u1"}
            )
        return save

    def test_bad_date_is_rejected(self):
        with self.assertRaises(HTTPException) as raised:
            self._update(deadline_date="not-a-date")
        self.assertEqual(raised.exception.status_code, 400)

    def test_document_deadline_cannot_be_moved(self):
        with self.assertRaises(HTTPException):
            self._update(deadline_date="2026-08-01")

    def test_new_time_is_notified_again(self):
        save = self._update(offset_type="same_day")
        self.assertIsNone(save.call_args.args[2]["notified_at"])


if __name__ == "__main__":
    unittest.main()
