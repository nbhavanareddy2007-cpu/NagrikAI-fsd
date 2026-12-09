"""Regression tests for the notification and reminder audit (one class per behaviour)."""

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi import HTTPException
from pymongo.errors import OperationFailure

from app import database
from app.routes.notifications import list_notifications, mark_notification_read
from app.routes.reminders import create_reminder, list_reminders, update_reminder
from app.schemas.reminder import CreateReminderRequest, ReminderChannels, UpdateReminderRequest
from app.services import reminder_service
from app.services.email_service import send_reminder_email

USER = {"id": "u1", "email": "citizen@example.com", "full_name": "Asha", "is_verified": True,
        "created_at": "2026-01-01T00:00:00Z",
        "notification_preferences": {"in_app": True, "email": True, "browser_push": False}}
NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)


def iso(dt):
    return dt.isoformat().replace("+00:00", "Z")


class LocalStoreCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        store = Path(tmp.name)
        for p in (
            patch.object(database, "_LOCAL_STORE_DIR", store),
            patch.object(database, "_LOCAL_STORE_FILE", store / "store.json"),
            patch.object(database, "_mongo_db", None),
            patch("app.routes.reminders._utc_now", return_value=NOW),
        ):
            p.start()
            self.addCleanup(p.stop)
        database.db.users.insert(dict(USER))
        self.user = {"id": "u1", "email": USER["email"]}

    def due_reminder(self, **fields):
        record = {
            "id": fields.pop("id", "r1"), "user_id": "u1", "title": "Pay property tax",
            "notes": "Counter 3", "document_label": "BBMP notice", "deadline_date": "2026-06-02",
            "remind_at": iso(datetime.now(timezone.utc) - timedelta(minutes=1)),
            "offset_type": "one_day_before", "status": "upcoming", "notified_at": None, **fields,
        }
        database.db.reminders.insert(record)
        return record


class ReminderChannelTests(LocalStoreCase):
    def test_new_reminder_stores_the_account_defaults(self):
        rem = create_reminder(CreateReminderRequest(title="Pay tax", deadline_date="2026-07-01"),
                              self.user)["reminder"]
        self.assertEqual(rem["channels"], {"in_app": True, "email": True, "browser_push": False})

    def test_explicit_choices_win_and_none_selected_is_rejected(self):
        rem = create_reminder(CreateReminderRequest(
            title="Pay tax", deadline_date="2026-07-01",
            channels=ReminderChannels(email=False)), self.user)["reminder"]
        self.assertEqual(rem["channels"]["email"], False)
        self.assertEqual(rem["channels"]["in_app"], True)
        with self.assertRaises(HTTPException) as raised:
            create_reminder(CreateReminderRequest(
                title="Pay tax", deadline_date="2026-07-02",
                channels=ReminderChannels(in_app=False, email=False, browser_push=False)), self.user)
        self.assertEqual(raised.exception.status_code, 400)

    def test_editing_channels_keeps_the_other_choices(self):
        rem = create_reminder(CreateReminderRequest(
            title="Pay tax", deadline_date="2026-07-01",
            channels=ReminderChannels(email=False)), self.user)["reminder"]
        updated = update_reminder(rem["id"], UpdateReminderRequest(
            channels=ReminderChannels(browser_push=True)), self.user)["reminder"]
        self.assertEqual(updated["channels"], {"in_app": True, "email": False, "browser_push": True})

    def test_reminder_without_stored_channels_follows_account_preferences(self):
        prefs_user = {**USER, "notification_preferences": {"in_app": False, "email": True}}
        self.assertEqual(
            reminder_service.channel_choices({"channels": {"in_app": True}}, prefs_user),
            {"in_app": True, "email": True, "browser_push": False},
        )
        self.assertEqual(reminder_service.channel_choices({}, prefs_user)["in_app"], False)


class SchedulerDeliveryTests(LocalStoreCase):
    def run_scheduler(self):
        with patch.object(reminder_service, "send_reminder_email",
                          return_value={"status": "sent", "note": "ok"}) as send_email, \
             patch.object(reminder_service, "send_reminder_push") as send_push:
            reminder_service.process_due_reminders()
        return send_email, send_push

    def test_due_reminder_notifies_once_with_a_message_and_records_each_channel(self):
        self.due_reminder(channels={"in_app": True, "email": False, "browser_push": False})
        send_email, send_push = self.run_scheduler()
        self.run_scheduler()  # a second pass must not notify again
        send_email.assert_not_called()
        send_push.assert_not_called()
        notes = database.db.notifications.list_by_user("u1")
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]["message"], "BBMP notice: deadline 2026-06-02. Counter 3")
        delivery = database.db.notification_logs.channels_by_reminder("u1")
        (channels,) = delivery.values()
        self.assertEqual(channels["in_app"]["status"], "sent")
        self.assertEqual(channels["email"]["status"], "disabled_by_preferences")
        self.assertIsNotNone(database.db.reminders.find_by_id_for_user("r1", "u1")["notified_at"])

    def test_a_reminder_claimed_by_another_instance_is_skipped(self):
        self.due_reminder()
        now = datetime.now(timezone.utc)
        self.assertTrue(database.db.reminders.claim("r1", "other-instance", iso(now),
                                                    iso(now + timedelta(minutes=5))))
        send_email, _ = self.run_scheduler()
        send_email.assert_not_called()
        self.assertEqual(database.db.notifications.list_by_user("u1"), [])

    def test_an_expired_claim_from_a_crashed_instance_is_taken_over(self):
        self.due_reminder()
        past = datetime.now(timezone.utc) - timedelta(minutes=10)
        database.db.reminders.claim("r1", "crashed", iso(past), iso(past + timedelta(minutes=5)))
        send_email, _ = self.run_scheduler()
        send_email.assert_called_once()
        reminder = database.db.reminders.find_by_id_for_user("r1", "u1")
        self.assertIsNone(reminder["claim_owner"])  # released after processing


class ReminderListingTests(LocalStoreCase):
    def test_reminders_carry_delivery_status_and_no_scheduler_fields(self):
        self.due_reminder()
        with patch.object(reminder_service, "send_reminder_email",
                          return_value={"status": "failed", "note": "SMTP down"}):
            reminder_service.process_due_reminders()
        (rem,) = list_reminders(self.user)["reminders"]
        self.assertEqual(rem["delivery"]["email"]["status"], "failed")
        self.assertEqual(rem["delivery"]["in_app"]["status"], "sent")
        self.assertNotIn("claim_owner", rem)
        self.assertNotIn("claim_until", rem)


class NotificationAccessTests(LocalStoreCase):
    def test_unread_count_covers_more_than_the_listed_page(self):
        for i in range(55):
            database.db.notifications.create_once({
                "id": f"n{i}", "user_id": "u1", "reminder_id": f"r{i}", "scheduled_for": "x",
                "title": "t", "created_at": f"2026-05-{i % 28 + 1:02d}T00:00:00Z", "read_at": None})
        result = list_notifications(self.user)
        self.assertEqual(len(result["notifications"]), 50)
        self.assertEqual(result["unread_count"], 55)

    def test_one_user_cannot_read_or_mark_another_users_notifications(self):
        database.db.notifications.create_once({
            "id": "n1", "user_id": "u1", "reminder_id": "r1", "scheduled_for": "x",
            "title": "t", "created_at": "2026-05-01T00:00:00Z", "read_at": None})
        intruder = {"id": "u2", "email": "other@example.com"}
        self.assertEqual(list_notifications(intruder)["notifications"], [])
        with self.assertRaises(HTTPException) as raised:
            mark_notification_read("n1", intruder)
        self.assertEqual(raised.exception.status_code, 404)
        self.assertEqual(database.db.notifications.count_unread("u1"), 1)


class DatabaseStartupTests(unittest.TestCase):
    def test_one_failing_index_does_not_discard_the_connection(self):
        conn = MagicMock()
        conn.__getitem__.return_value.create_index.side_effect = [
            OperationFailure("E11000 duplicate key")] + [None] * 50
        database._ensure_indexes(conn)  # logs the failure, does not raise
        self.assertEqual(conn.__getitem__.return_value.create_index.call_count, len(database._INDEXES))


class ReminderEmailTests(unittest.TestCase):
    def test_line_breaks_in_a_title_do_not_break_the_email(self):
        with patch("app.services.email_service.is_smtp_configured", return_value=False):
            result = send_reminder_email("a@example.com", "Asha", "Pay\r\nBcc: x@evil.test tax",
                                         "Notice", "2026-06-02")
        self.assertEqual(result["status"], "preview_logged")


if __name__ == "__main__":
    unittest.main()
