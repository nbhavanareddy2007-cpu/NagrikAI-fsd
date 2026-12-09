"""Regression tests for the second bug sweep (one test class per fixed bug)."""

import asyncio
import json
import tempfile
import threading
import unicodedata
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from pymongo.errors import DuplicateKeyError

from app import database
from app.routes import auth as auth_routes
from app.routes.reminders import create_reminder, update_reminder
from app.schemas.auth import LoginRequest, RegisterRequest, ResetPasswordRequest
from app.schemas.reminder import CreateReminderRequest, UpdateReminderRequest
from app.services import ai_service, reminder_service
from app.services.government_source_service import detect_authority_scope_from_text
from app.services.ocr_service import OcrExtractionResult
from app.utils.date_parser import is_validated_actionable_deadline

USER = {"id": "u1", "email": "a@example.com", "password_hash": "hash", "is_verified": True,
        "full_name": "A User", "created_at": "2026-01-01T00:00:00Z"}


class LoginLockoutTests(unittest.TestCase):
    def setUp(self):
        auth_routes._login_failures.clear()
        self.addCleanup(auth_routes._login_failures.clear)

    def _login(self, password):
        with (
            patch("app.routes.auth.db.users.find_by_email", return_value=USER),
            patch("app.routes.auth.verify_secret", side_effect=lambda p, _h: p == "right"),
            patch("app.routes.auth.sign_jwt", return_value="token"),
        ):
            return auth_routes.login(LoginRequest(email=USER["email"], password=password))

    def _assert_status(self, password, status_code):
        with self.assertRaises(HTTPException) as raised:
            self._login(password)
        self.assertEqual(raised.exception.status_code, status_code)

    def test_password_reset_lifts_the_lockout(self):
        for _ in range(5):
            self._assert_status("wrong", 401)
        self._assert_status("right", 429)

        with (
            patch("app.routes.auth.db.users.find_by_email", return_value=USER),
            patch("app.routes.auth._validate_auth_code", return_value=True),
            patch("app.routes.auth.db.users.update_by_id"),
            patch("app.routes.auth.db.email_verifications.delete"),
        ):
            auth_routes.reset_password(ResetPasswordRequest(
                email=USER["email"], verification_code="123456",
                new_password="new-password", confirm_password="new-password",
            ))

        self.assertEqual(self._login("right")["token"], "token")

    def test_successful_login_ends_the_failure_streak(self):
        for _ in range(4):
            self._assert_status("wrong", 401)
        self._login("right")
        self._assert_status("wrong", 401)
        self.assertEqual(self._login("right")["token"], "token")


class SignupRaceTests(unittest.TestCase):
    def test_losing_a_signup_race_is_a_conflict_not_a_server_error(self):
        payload = RegisterRequest(full_name="A User", email="a@example.com",
                                  password="password1", confirm_password="password1")
        for error in (DuplicateKeyError("dup"), ValueError("Duplicate email")):
            with self.subTest(error=type(error).__name__):
                with (
                    patch("app.routes.auth.db.users.find_by_email", return_value=None),
                    patch("app.routes.auth.db.users.insert", side_effect=error),
                    patch("app.routes.auth._require_smtp"),
                    patch("app.routes.auth._issue_auth_code") as issue_code,
                    patch("app.routes.auth.hash_secret", return_value="hash"),
                ):
                    with self.assertRaises(HTTPException) as raised:
                        auth_routes.register(payload)
                self.assertEqual(raised.exception.status_code, 409)
                issue_code.assert_not_called()


class ReminderValidationTests(unittest.TestCase):
    user = {"id": "u1", "email": "a@example.com"}

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Path(tmp.name)
        for p in (
            patch.object(database, "_LOCAL_STORE_DIR", store),
            patch.object(database, "_LOCAL_STORE_FILE", store / "store.json"),
            patch.object(database, "_mongo_db", None),
            patch("app.routes.reminders._utc_now",
                  return_value=datetime(2026, 6, 1, tzinfo=timezone.utc)),
        ):
            p.start()
            self.addCleanup(p.stop)
        self.reminder = create_reminder(
            CreateReminderRequest(title="Pay tax", document_label="Tax Notice",
                                  deadline_date="2026-07-01"),
            self.user,
        )["reminder"]

    def _update(self, **fields):
        return update_reminder(self.reminder["id"], UpdateReminderRequest(**fields), self.user)

    def test_blank_title_is_rejected_on_update(self):
        with self.assertRaises(HTTPException) as raised:
            self._update(title="   ")
        self.assertEqual(raised.exception.status_code, 400)

    def test_document_label_can_be_edited(self):
        self.assertEqual(self._update(document_label=" New Label ")["reminder"]["document_label"],
                         "New Label")
        # An empty label keeps the current one instead of blanking it.
        self.assertEqual(self._update(document_label="  ")["reminder"]["document_label"],
                         "New Label")

    def test_reminder_time_in_the_past_is_rejected_on_create(self):
        for deadline, offset in (("2026-06-01", "one_day_before"), ("2026-06-05", "seven_days_before")):
            with self.subTest(deadline=deadline, offset=offset):
                with self.assertRaises(HTTPException) as raised:
                    create_reminder(CreateReminderRequest(title="Late", deadline_date=deadline,
                                                          offset_type=offset), self.user)
                self.assertEqual(raised.exception.status_code, 400)
        with self.assertRaises(HTTPException):
            create_reminder(CreateReminderRequest(
                title="Late", deadline_date="2026-07-01", offset_type="custom",
                custom_datetime="2026-05-31T10:00"), self.user)

    def test_moving_the_time_into_the_past_is_rejected_but_renaming_is_not(self):
        with self.assertRaises(HTTPException) as raised:
            self._update(deadline_date="2026-06-01")
        self.assertEqual(raised.exception.status_code, 400)
        # Once the reminder's own time has passed, it can still be renamed.
        with patch("app.routes.reminders._utc_now",
                   return_value=datetime(2026, 7, 2, tzinfo=timezone.utc)):
            self.assertEqual(self._update(title="Renamed")["reminder"]["title"], "Renamed")


class DeadlineUnicodeNormalizationTests(unittest.TestCase):
    def test_decomposed_indic_pdf_text_keeps_a_usable_deadline(self):
        # PDFs often hold Indic vowel signs decomposed (NFD); the AI answers composed (NFC).
        sentence = "അവസാന തീയതി 15/01/2027 തൊഴിൽ നികുതി അടയ്ക്കണം"
        doc_text = "അറിയിപ്പ്. " + unicodedata.normalize("NFD", sentence) + "."

        class FakeLlm:
            def generate_text(self, **_kwargs):
                return json.dumps({"important_dates": [{
                    "label": "Last date", "original_date_text": "15/01/2027",
                    "date_type": "payment_deadline", "surrounding_context": sentence,
                    "associated_action": "അടയ്ക്കണം", "is_actionable_deadline": True,
                    "confidence": "high", "explanation": "Pay by this date."}]})

        result = ai_service._run_stage6_detailed_analysis(
            llm=FakeLlm(), extracted_text=doc_text,
            classification={"classification": "Government Document", "document_type": "Notice",
                            "document_category": "Tax", "issuing_authority": "X",
                            "issuing_department": "Y"},
            ocr=OcrExtractionResult(extracted_text=doc_text, ocr_quality="high",
                                    confidence_score=94, page_count=1, readable_pages=1,
                                    source_method="pymupdf_pdf_text", is_readable=True),
            ocr_confidence_note="", selected_state="Kerala", detected_state="Kerala",
            language="Malayalam", matched_sources=[], official_source_note="",
            matched_schemes=[],
        )
        date_item = result["important_dates"][0]
        self.assertTrue(date_item["is_actionable_deadline"])
        self.assertTrue(date_item["surrounding_context"])
        # The same check runs again when a reminder is created from this date.
        self.assertTrue(is_validated_actionable_deadline(date_item))


class CentralOfficeInStateCityTests(unittest.TestCase):
    def test_cpc_bengaluru_income_tax_notice_is_central(self):
        text = ("Government of India, Income Tax Department, CPC Bengaluru. "
                "Intimation under Section 143(1). Assessment Year 2025-26.")
        for ai_state in ("Unknown", "Central Government"):
            with self.subTest(ai_state=ai_state):
                result = detect_authority_scope_from_text(text, ai_state)
                self.assertEqual(result, {"isCentral": True, "detectedState": "Central Government"})

    def test_regional_office_city_needs_the_ai_to_agree(self):
        text = ("Ministry of External Affairs, Regional Passport Office, Bengaluru. "
                "Government of India.")
        self.assertTrue(detect_authority_scope_from_text(text, "Central Government")["isCentral"])
        self.assertEqual(detect_authority_scope_from_text(text, "Unknown")["detectedState"],
                         "Karnataka")

    def test_state_document_mentioning_aadhaar_stays_a_state_document(self):
        text = ("Government of Karnataka, BESCOM bill, Bengaluru. Link your Aadhaar. "
                "Government of India scheme.")
        self.assertEqual(detect_authority_scope_from_text(text, "Karnataka"),
                         {"isCentral": False, "detectedState": "Karnataka"})


class SchedulerStartupTests(unittest.TestCase):
    def test_first_reminder_pass_runs_off_the_event_loop(self):
        ran = threading.Event()
        seen = {}

        def fake_pass():
            seen["thread"] = threading.current_thread()
            ran.set()

        async def scenario():
            seen["loop_thread"] = threading.current_thread()
            with patch.object(reminder_service, "process_due_reminders", fake_pass):
                reminder_service.start_reminder_scheduler()
                try:
                    self.assertFalse(ran.is_set(), "startup must not run the pass inline")
                    for _ in range(100):
                        if ran.is_set():
                            break
                        await asyncio.sleep(0.05)
                finally:
                    reminder_service.stop_reminder_scheduler()

        asyncio.run(scenario())
        self.assertTrue(ran.is_set(), "the first pass should still run promptly")
        self.assertIsNot(seen["thread"], seen["loop_thread"])


if __name__ == "__main__":
    unittest.main()
