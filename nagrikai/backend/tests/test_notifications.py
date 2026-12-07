import asyncio
import threading
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from app.models.domain import DEFAULT_NOTIFICATION_PREFERENCES
from app.routes.auth import sanitize_user
from app.routes.notifications import list_notifications
from app.routes.users import update_notification_preferences
from app.schemas.auth import UpdateNotificationPreferencesRequest
from app.services.reminder_service import process_due_reminders


class NotificationPreferenceTests(unittest.TestCase):
    def test_existing_users_get_email_only_default_preferences(self):
        user = sanitize_user(
            {
                "id": "user-1",
                "full_name": "Citizen",
                "email": "citizen@example.com",
                "created_at": "2026-06-24T12:00:00Z",
            }
        )
        self.assertEqual(
            user["notification_preferences"], DEFAULT_NOTIFICATION_PREFERENCES
        )

    def test_preferences_are_saved_as_explicit_channel_flags(self):
        updated_user = {
            "id": "user-1",
            "full_name": "Citizen",
            "email": "citizen@example.com",
            "created_at": "2026-06-24T12:00:00Z",
            "notification_preferences": {
                "in_app": True,
                "email": False,
                "browser_push": False,
            },
        }
        payload = UpdateNotificationPreferencesRequest(
            in_app=True,
            email=False,
            browser_push=False,
        )
        with patch(
            "app.routes.users.db.users.update_by_id", return_value=updated_user
        ) as update_user:
            asyncio.run(
                update_notification_preferences(
                    payload, current_user={"id": "user-1"}
                )
            )
        saved_patch = update_user.call_args.args[1]
        self.assertEqual(
            saved_patch["notification_preferences"],
            {"in_app": True, "email": False, "browser_push": False},
        )

    def test_browser_push_cannot_be_enabled_without_server_configuration(self):
        payload = UpdateNotificationPreferencesRequest(
            in_app=False,
            email=True,
            browser_push=True,
        )
        with patch(
            "app.routes.users.get_settings",
            return_value=SimpleNamespace(push_configured=False),
        ):
            with self.assertRaises(HTTPException) as raised:
                asyncio.run(
                    update_notification_preferences(
                        payload, current_user={"id": "user-1"}
                    )
                )
        self.assertEqual(raised.exception.status_code, 503)

    def test_due_reminder_uses_in_app_preference_without_sending_email(self):
        reminder = {
            "id": "reminder-1",
            "user_id": "user-1",
            "remind_at": "2026-06-24T12:00:00Z",
            "title": "Submit application",
            "deadline_date": "2026-06-25",
            "status": "upcoming",
        }
        user = {
            "id": "user-1",
            "email": "citizen@example.com",
            "full_name": "Citizen",
            "notification_preferences": {"in_app": True, "email": False},
        }
        with (
            patch("app.services.reminder_service._process_lock", threading.Lock()),
            patch("app.services.reminder_service.db") as mocked_db,
            patch("app.services.reminder_service.send_reminder_email") as send_email,
        ):
            mocked_db.reminders.find_due_upcoming.return_value = [reminder]
            mocked_db.notification_logs.find_by_reminder.return_value = None
            mocked_db.users.find_by_id.return_value = user
            process_due_reminders()

        mocked_db.notifications.create_once.assert_called_once()
        send_email.assert_not_called()
        self.assertEqual(mocked_db.notification_logs.update_channel.call_count, 3)

    def test_failed_email_retries_without_duplicating_completed_channels(self):
        reminder = {
            "id": "reminder-2",
            "user_id": "user-2",
            "remind_at": "2026-06-24T12:00:00Z",
            "title": "Submit application",
            "deadline_date": "2026-06-25",
            "status": "upcoming",
        }
        user = {
            "id": "user-2",
            "email": "citizen@example.com",
            "full_name": "Citizen",
            "notification_preferences": {
                "in_app": True,
                "email": True,
                "browser_push": False,
            },
        }
        channel_state = {}

        def find_log(reminder_id, scheduled_for):
            if not reminder_id or not scheduled_for:
                return None
            return {"channels": dict(channel_state)} if channel_state else None

        def update_channel(log, channel, status, note, **kwargs):
            channel_state[channel] = {
                "status": status,
                "note": note,
                "updated_at": log["sent_at"],
                **kwargs,
            }

        with (
            patch("app.services.reminder_service._process_lock", threading.Lock()),
            patch("app.services.reminder_service.db") as mocked_db,
            patch(
                "app.services.reminder_service.send_reminder_email",
                side_effect=[
                    {"status": "failed", "note": "temporary SMTP failure"},
                    {"status": "sent", "note": "Delivered via SMTP."},
                ],
            ) as send_email,
            patch("app.services.reminder_service.send_reminder_push"),
            patch("app.services.reminder_service._RETRY_DELAY", timedelta(0)),
        ):
            mocked_db.reminders.find_due_upcoming.return_value = [reminder]
            mocked_db.users.find_by_id.return_value = user
            mocked_db.notification_logs.find_by_reminder.side_effect = find_log
            mocked_db.notification_logs.update_channel.side_effect = update_channel

            process_due_reminders()
            process_due_reminders()

        mocked_db.notifications.create_once.assert_called_once()
        self.assertEqual(send_email.call_count, 2)
        self.assertEqual(channel_state["email"]["status"], "sent")
        self.assertEqual(channel_state["in_app"]["status"], "sent")
        self.assertEqual(channel_state["browser_push"]["status"], "disabled_by_preferences")

    def test_push_retry_skips_subscriptions_already_notified(self):
        reminder = {
            "id": "reminder-3",
            "user_id": "user-3",
            "remind_at": "2026-06-24T12:00:00Z",
            "title": "Submit application",
            "deadline_date": "2026-06-25",
            "status": "upcoming",
        }
        user = {
            "id": "user-3",
            "email": "citizen@example.com",
            "full_name": "Citizen",
            "notification_preferences": {
                "in_app": False,
                "email": False,
                "browser_push": True,
            },
        }
        channel_state = {}

        def find_log(reminder_id, scheduled_for):
            if not reminder_id or not scheduled_for:
                return None
            return {"channels": dict(channel_state)} if channel_state else None

        def update_channel(log, channel, status, note, **kwargs):
            channel_state[channel] = {
                "status": status,
                "note": note,
                "updated_at": log["sent_at"],
                **kwargs,
            }

        with (
            patch("app.services.reminder_service._process_lock", threading.Lock()),
            patch("app.services.reminder_service.db") as mocked_db,
            patch(
                "app.services.reminder_service.send_reminder_push",
                side_effect=[
                    {
                        "status": "partial",
                        "note": "One subscription failed.",
                        "sent_endpoints": ["https://fcm.googleapis.com/sent"],
                    },
                    {
                        "status": "sent",
                        "note": "All subscriptions notified.",
                        "sent_endpoints": [
                            "https://fcm.googleapis.com/sent",
                            "https://fcm.googleapis.com/retry",
                        ],
                    },
                ],
            ) as send_push,
            patch("app.services.reminder_service._RETRY_DELAY", timedelta(0)),
        ):
            mocked_db.reminders.find_due_upcoming.return_value = [reminder]
            mocked_db.users.find_by_id.return_value = user
            mocked_db.notification_logs.find_by_reminder.side_effect = find_log
            mocked_db.notification_logs.update_channel.side_effect = update_channel

            process_due_reminders()
            process_due_reminders()

        self.assertEqual(send_push.call_count, 2)
        self.assertEqual(
            send_push.call_args_list[1].kwargs["already_sent"],
            ["https://fcm.googleapis.com/sent"],
        )
        self.assertEqual(channel_state["browser_push"]["status"], "sent")

    def test_legacy_success_log_does_not_resend_email_after_upgrade(self):
        reminder = {
            "id": "reminder-4",
            "user_id": "user-4",
            "remind_at": "2026-06-24T12:00:00Z",
            "title": "Submit application",
            "deadline_date": "2026-06-25",
            "status": "upcoming",
        }
        user = {
            "id": "user-4",
            "email": "citizen@example.com",
            "full_name": "Citizen",
            "notification_preferences": {
                "in_app": False,
                "email": True,
                "browser_push": False,
            },
        }
        legacy_log = {
            "id": "log-4",
            "delivery_status": "sent",
            "delivery_note": "Delivered via SMTP.",
        }
        with (
            patch("app.services.reminder_service._process_lock", threading.Lock()),
            patch("app.services.reminder_service.db") as mocked_db,
            patch("app.services.reminder_service.send_reminder_email") as send_email,
        ):
            mocked_db.reminders.find_due_upcoming.return_value = [reminder]
            mocked_db.users.find_by_id.return_value = user
            mocked_db.notification_logs.find_by_reminder.return_value = legacy_log
            process_due_reminders()

        send_email.assert_not_called()
        self.assertIn(
            ("email", "sent", "Delivered via SMTP."),
            [
                call.args[1:4]
                for call in mocked_db.notification_logs.update_channel.call_args_list
            ],
        )

    def test_notification_list_returns_unread_count(self):
        notifications = [{"read_at": None}, {"read_at": "2026-06-24T12:00:00Z"}]
        with patch(
            "app.routes.notifications.db.notifications.list_by_user",
            return_value=notifications,
        ):
            result = asyncio.run(
                list_notifications(current_user={"id": "user-1"})
            )
        self.assertEqual(result["unread_count"], 1)


if __name__ == "__main__":
    unittest.main()
