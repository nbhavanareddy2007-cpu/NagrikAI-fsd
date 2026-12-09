"""Regression tests for the code-review fixes (one test per fixed bug)."""

from io import BytesIO
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException, UploadFile
from fastapi.security import HTTPAuthorizationCredentials
from starlette.datastructures import Headers

from app import database
from app.routes import auth as auth_routes
from app.routes.documents import (
    _build_auto_reminder_records,
    _public,
    _translated_view,
    analyze_document,
)
from app.routes.reminders import create_reminder, update_reminder
from app.routes.users import update_profile
from app.schemas.auth import LoginRequest, UpdateProfileRequest
from app.schemas.reminder import CreateReminderRequest, UpdateReminderRequest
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


class AutomaticReminderTests(unittest.TestCase):
    def test_only_future_validated_deadlines_create_reminders(self):
        future = {
            "date_type": "payment_deadline",
            "original_date_text": "24/06/2026",
            "normalized_date": "2026-06-24",
            "surrounding_context": "Payment is due by 24/06/2026.",
            "associated_action": "Payment",
            "is_actionable_deadline": True,
            "is_inferred": False,
            "confidence": "high",
        }
        past = {
            **future,
            "original_date_text": "24/06/2025",
            "normalized_date": "2025-06-24",
            "surrounding_context": "Payment is due by 24/06/2025.",
        }
        ordinary_date = {**future, "date_type": "event_date"}

        reminders = _build_auto_reminder_records(
            {
                "is_project_relevant": True,
                "document_label": "Payment Notice",
                "important_dates": [ordinary_date, future, past],
            },
            "a1",
            "u1",
            "2026-06-01T00:00:00Z",
        )

        self.assertEqual(len(reminders), 1)
        self.assertEqual(reminders[0]["source_date_index"], 1)
        self.assertEqual(reminders[0]["offset_type"], "one_day_before")
        self.assertEqual(reminders[0]["remind_at"], "2026-06-23T03:30:00Z")

    def test_non_project_documents_do_not_create_reminders(self):
        reminders = _build_auto_reminder_records(
            {
                "is_project_relevant": False,
                "important_dates": [],
            },
            "a1",
            "u1",
            "2026-06-01T00:00:00Z",
        )
        self.assertEqual(reminders, [])

    def test_analysis_saves_and_returns_automatic_reminders(self):
        deadline = {
            "date_type": "payment_deadline",
            "original_date_text": "15/01/2027",
            "normalized_date": "2027-01-15",
            "surrounding_context": "Payment is due by 15/01/2027.",
            "associated_action": "Payment",
            "is_actionable_deadline": True,
            "is_inferred": False,
            "confidence": "high",
        }
        analysis = {
            "state_mismatch": False,
            "ocr_quality": "high",
            "is_project_relevant": True,
            "document_label": "Payment Notice",
            "document_type": "Government Notice",
            "important_dates": [deadline],
        }
        with (
            patch(
                "app.routes.documents.get_settings",
                return_value=SimpleNamespace(max_upload_bytes=1024, max_upload_mb=1),
            ),
            patch("app.routes.documents.extract_and_validate_document"),
            patch(
                "app.routes.documents.analyze_document_pipeline",
                return_value=analysis,
            ),
            patch("app.routes.documents.db.analyses.insert"),
            patch(
                "app.routes.documents.db.analyses.update_for_user",
                return_value={"analysis_id": "saved"},
            ) as update_analysis,
            patch("app.routes.documents.db.reminders.insert") as insert_reminder,
        ):
            result = analyze_document(
                file=UploadFile(
                    filename="notice.pdf",
                    file=BytesIO(b"%PDF-1.7\n%test"),  # the route checks the real file type
                    headers=Headers({"content-type": "application/pdf"}),
                ),
                selected_state="Karnataka",
                language="English",
                confirm_detected_state="false",
                current_user={"id": "u1"},
            )

        reminders = result["analysis"]["auto_created_reminders"]
        self.assertEqual(len(reminders), 1)
        self.assertEqual(reminders[0]["offset_type"], "one_day_before")
        self.assertEqual(reminders[0]["source_date_index"], 0)
        insert_reminder.assert_called_once_with(reminders[0])
        self.assertEqual(
            update_analysis.call_args.args[2]["auto_created_reminders"], reminders
        )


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

    def setUp(self):
        # The fixture dates are in mid-2026; pin "now" before them.
        clock = patch(
            "app.routes.reminders._utc_now",
            return_value=datetime(2026, 6, 1, tzinfo=timezone.utc),
        )
        clock.start()
        self.addCleanup(clock.stop)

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

    def test_custom_reminder_without_new_datetime_keeps_existing_time(self):
        existing = {**self.existing, "offset_type": "custom"}
        with (
            patch(
                "app.routes.reminders.db.reminders.find_by_id_for_user",
                return_value=existing,
            ),
            patch("app.routes.reminders.db.reminders.update_for_user") as save,
        ):
            update_reminder(
                "r1", UpdateReminderRequest(), current_user={"id": "u1"}
            )
        self.assertEqual(save.call_args.args[2]["remind_at"], existing["remind_at"])


class ReminderCreateValidationTests(unittest.TestCase):
    def test_invalid_offset_and_missing_custom_datetime_are_rejected(self):
        for offset, custom_datetime in (
            ("invalid-offset", None),
            ("custom", None),
        ):
            with self.subTest(offset=offset):
                with self.assertRaises(HTTPException) as raised:
                    create_reminder(
                        CreateReminderRequest(
                            title="Test reminder",
                            deadline_date="2026-06-24",
                            offset_type=offset,
                            custom_datetime=custom_datetime,
                        ),
                        current_user={"id": "u1"},
                    )
                self.assertEqual(raised.exception.status_code, 400)


class ProfileValidationTests(unittest.TestCase):
    def test_invalid_profile_fields_are_rejected_instead_of_ignored(self):
        for fields in (
            {"full_name": " "},
            {"preferred_state": "Unknown"},
        ):
            with self.subTest(fields=fields):
                with patch("app.routes.users.db.users.update_by_id") as update:
                    with self.assertRaises(HTTPException) as raised:
                        update_profile(
                            UpdateProfileRequest(**fields),
                            current_user={"id": "u1"},
                        )
                self.assertEqual(raised.exception.status_code, 400)
                update.assert_not_called()


if __name__ == "__main__":
    unittest.main()
