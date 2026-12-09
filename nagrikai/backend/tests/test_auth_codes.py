import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi import HTTPException

from app.routes.auth import (
    _code_digest,
    _validate_auth_code,
    login,
    register,
    resend_verification,
    reset_password,
    verify_email,
)
from app.schemas.auth import (
    LoginRequest,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    VerifyEmailRequest,
)


class AuthCodeTests(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 6, 24, 12, 0, tzinfo=timezone.utc)
        self.email = "citizen@example.com"
        self.purpose = "password_reset"
        self.code = "123456"
        self.record = {
            "email": self.email,
            "purpose": self.purpose,
            "code_hash": _code_digest(self.email, self.purpose, self.code),
            "attempts": 0,
            "expires_at": (self.now + timedelta(minutes=5))
            .isoformat()
            .replace("+00:00", "Z"),
        }

    def test_accepts_valid_unexpired_code(self):
        with (
            patch("app.routes.auth.db") as mocked_db,
            patch("app.routes.auth._utc_now", return_value=self.now),
        ):
            mocked_db.email_verifications.consume_attempt.return_value = self.record
            self.assertTrue(
                _validate_auth_code(self.email, self.purpose, self.code)
            )
            mocked_db.email_verifications.delete.assert_not_called()

    def test_rejects_wrong_code_and_counts_attempt(self):
        with (
            patch("app.routes.auth.db") as mocked_db,
            patch("app.routes.auth._utc_now", return_value=self.now),
        ):
            mocked_db.email_verifications.consume_attempt.return_value = self.record
            self.assertFalse(
                _validate_auth_code(self.email, self.purpose, "000000")
            )
            mocked_db.email_verifications.consume_attempt.assert_called_once_with(
                self.email, self.purpose, 5
            )

    def test_rejects_expired_or_exhausted_code(self):
        expired = {
            **self.record,
            "expires_at": (self.now - timedelta(seconds=1))
            .isoformat()
            .replace("+00:00", "Z"),
        }
        with (
            patch("app.routes.auth.db") as mocked_db,
            patch("app.routes.auth._utc_now", return_value=self.now),
        ):
            mocked_db.email_verifications.consume_attempt.return_value = expired
            self.assertFalse(
                _validate_auth_code(self.email, self.purpose, self.code)
            )
            mocked_db.email_verifications.delete.assert_called_once_with(
                self.email, self.purpose
            )

        with (
            patch("app.routes.auth.db") as mocked_db,
            patch("app.routes.auth._utc_now", return_value=self.now),
        ):
            # No attempts left: the database returns nothing.
            mocked_db.email_verifications.consume_attempt.return_value = None
            self.assertFalse(
                _validate_auth_code(self.email, self.purpose, self.code)
            )

    def test_login_blocks_unverified_account(self):
        user = {
            "id": "user-1",
            "email": self.email,
            "password_hash": "stored-hash",
            "is_verified": False,
        }
        with (
            patch("app.routes.auth.db.users.find_by_email", return_value=user),
            patch("app.routes.auth.verify_secret", return_value=True),
        ):
            with self.assertRaises(HTTPException) as raised:
                login(LoginRequest(email=self.email, password="secret"))
        self.assertEqual(raised.exception.status_code, 403)

    def test_verified_user_can_log_in(self):
        user = {
            "id": "user-1",
            "full_name": "Citizen User",
            "email": self.email,
            "password_hash": "stored-hash",
            "is_verified": True,
            "created_at": "2026-06-24T11:00:00Z",
        }
        with (
            patch("app.routes.auth._recent_login_failures", return_value=[]),
            patch("app.routes.auth.db.users.find_by_email", return_value=user),
            patch("app.routes.auth.verify_secret", return_value=True),
            patch("app.routes.auth.sign_jwt", return_value="session-token"),
        ):
            result = login(LoginRequest(email=self.email, password="secret"))

        self.assertEqual(result["token"], "session-token")
        self.assertTrue(result["user"]["is_verified"])

    def test_registration_creates_unverified_user_without_login_token(self):
        payload = RegisterRequest(
            full_name="Citizen User",
            email=self.email,
            password="strong-password",
            confirm_password="strong-password",
            preferred_language="English",
        )
        with (
            patch("app.routes.auth.db.users.find_by_email", return_value=None),
            patch("app.routes.auth.db.users.insert") as insert_user,
            patch("app.routes.auth._require_smtp"),
            patch("app.routes.auth._issue_auth_code"),
            patch("app.routes.auth.hash_secret", return_value="password-hash"),
        ):
            result = register(payload)

        self.assertNotIn("token", result)
        inserted_user = insert_user.call_args.args[0]
        self.assertFalse(inserted_user["is_verified"])
        self.assertEqual(inserted_user["password_hash"], "password-hash")

    def test_verification_returns_session_after_valid_code(self):
        user = {
            "id": "user-1",
            "email": self.email,
            "full_name": "Citizen User",
            "created_at": "2026-06-24T11:00:00Z",
            "is_verified": False,
        }
        updated_user = {**user, "is_verified": True}
        payload = VerifyEmailRequest(email=self.email, verification_code=self.code)
        with (
            patch("app.routes.auth.db.users.find_by_email", return_value=user),
            patch("app.routes.auth._validate_auth_code", return_value=True),
            patch("app.routes.auth.db.users.update_by_id", return_value=updated_user),
            patch("app.routes.auth.db.email_verifications.delete") as delete_code,
            patch("app.routes.auth.sign_jwt", return_value="session-token"),
        ):
            result = verify_email(payload)

        self.assertEqual(result["token"], "session-token")
        self.assertTrue(result["user"]["is_verified"])
        delete_code.assert_called_once_with(self.email, "email_verification")

    def test_verification_rejects_invalid_or_expired_code(self):
        user = {
            "id": "user-1",
            "email": self.email,
            "full_name": "Citizen User",
            "created_at": "2026-06-24T11:00:00Z",
            "is_verified": False,
        }
        payload = VerifyEmailRequest(email=self.email, verification_code=self.code)
        with (
            patch("app.routes.auth.db.users.find_by_email", return_value=user),
            patch("app.routes.auth._validate_auth_code", return_value=False),
            patch("app.routes.auth.db.users.update_by_id") as update_user,
        ):
            with self.assertRaises(HTTPException) as raised:
                verify_email(payload)

        self.assertEqual(raised.exception.status_code, 400)
        update_user.assert_not_called()

    def test_resend_verification_sends_code_for_unverified_user(self):
        user = {
            "id": "user-1",
            "email": self.email,
            "full_name": "Citizen User",
            "is_verified": False,
        }
        payload = ResendVerificationRequest(email=self.email)
        with (
            patch("app.routes.auth._require_smtp"),
            patch("app.routes.auth.db.users.find_by_email", return_value=user),
            patch("app.routes.auth._is_resend_rate_limited", return_value=False),
            patch("app.routes.auth._issue_auth_code") as issue_code,
        ):
            result = resend_verification(payload)

        issue_code.assert_called_once_with(user, "email_verification")
        self.assertIn("verification code", result["message"])

    def test_password_reset_rejects_invalid_code_without_changing_password(self):
        payload = ResetPasswordRequest(
            email=self.email,
            verification_code="000000",
            new_password="new-password",
            confirm_password="new-password",
        )
        user = {
            "id": "user-1",
            "email": self.email,
            "password_hash": "stored-hash",
        }
        with (
            patch("app.routes.auth.db.users.find_by_email", return_value=user),
            patch("app.routes.auth._validate_auth_code", return_value=False),
            patch("app.routes.auth.db.users.update_by_id") as update_user,
        ):
            with self.assertRaises(HTTPException) as raised:
                reset_password(payload)
        self.assertEqual(raised.exception.status_code, 400)
        update_user.assert_not_called()

    def test_password_reset_does_not_mark_email_verified(self):
        payload = ResetPasswordRequest(
            email=self.email,
            verification_code=self.code,
            new_password="new-password",
            confirm_password="new-password",
        )
        user = {
            "id": "user-1",
            "email": self.email,
            "password_hash": "stored-hash",
            "is_verified": False,
        }
        with (
            patch("app.routes.auth.db.users.find_by_email", return_value=user),
            patch("app.routes.auth._validate_auth_code", return_value=True),
            patch("app.routes.auth.hash_secret", return_value="new-hash"),
            patch("app.routes.auth.db.users.update_by_id") as update_user,
            patch("app.routes.auth.db.email_verifications.delete"),
        ):
            result = reset_password(payload)

        self.assertIn("successfully", result["message"])
        update_patch = update_user.call_args.args[1]
        self.assertNotIn("is_verified", update_patch)
        self.assertEqual(update_patch["password_hash"], "new-hash")


if __name__ == "__main__":
    unittest.main()
