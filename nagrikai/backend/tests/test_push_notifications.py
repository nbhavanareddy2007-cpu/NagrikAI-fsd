import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import HTTPException

from app.routes.users import _validate_push_endpoint
from app.services.push_service import send_reminder_push


class PushSubscriptionSecurityTests(unittest.TestCase):
    def test_only_supported_https_push_endpoints_are_accepted(self):
        _validate_push_endpoint("https://fcm.googleapis.com/fcm/send/subscription")
        with self.assertRaises(HTTPException):
            _validate_push_endpoint("http://127.0.0.1/internal")
        with self.assertRaises(HTTPException):
            _validate_push_endpoint("https://example.com/push")


class PushDeliveryTests(unittest.TestCase):
    def test_expired_subscription_is_removed(self):
        class FakeWebPushException(Exception):
            def __init__(self):
                self.response = SimpleNamespace(status_code=410)

        fake_pywebpush = SimpleNamespace(
            WebPushException=FakeWebPushException,
            webpush=Mock(side_effect=FakeWebPushException()),
        )
        user = {
            "id": "user-1",
            "push_subscriptions": [
                {
                    "endpoint": "https://fcm.googleapis.com/fcm/send/expired",
                    "keys": {"p256dh": "key", "auth": "secret"},
                }
            ],
        }
        reminder = {"title": "Submit form", "deadline_date": "2026-06-25"}
        settings = SimpleNamespace(
            push_configured=True,
            vapid_private_key="private",
            vapid_subject="mailto:admin@example.com",
        )

        with (
            patch.dict(sys.modules, {"pywebpush": fake_pywebpush}),
            patch("app.services.push_service.get_settings", return_value=settings),
            patch("app.services.push_service.db") as mocked_db,
        ):
            result = send_reminder_push(user, reminder)

        mocked_db.users.remove_push_subscription.assert_called_once_with(
            "user-1", user["push_subscriptions"][0]["endpoint"]
        )
        self.assertEqual(result["status"], "no_subscription")
        self.assertEqual(result["sent_endpoints"], [])


if __name__ == "__main__":
    unittest.main()
