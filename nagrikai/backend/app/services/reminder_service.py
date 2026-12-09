from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.database import db
from app.models.domain import DEFAULT_NOTIFICATION_PREFERENCES
from app.services.email_service import send_reminder_email
from app.services.push_service import send_reminder_push

logger = logging.getLogger("nagrikai.scheduler")

_scheduler: Optional[AsyncIOScheduler] = None
_process_lock = threading.Lock()
# Identifies this process when claiming reminders, so parallel instances don't both deliver.
_INSTANCE_ID = uuid.uuid4().hex
_CLAIM_SECONDS = 300  # longer than one reminder's slowest delivery (SMTP + push timeouts)
_RETRY_DELAY = timedelta(minutes=5)
_MAX_ATTEMPTS = 3
_CHANNELS = ("in_app", "email", "browser_push")


_COMPLETED_CHANNEL_STATUSES = {
    "sent",
    "disabled_by_preferences",
    "preview_logged",
    "not_configured",
    "no_subscription",
    "legacy_completed",
}


def _channel_done(channel: Dict[str, Any]) -> bool:
    """Delivered, skipped on purpose, or out of retries."""
    status = channel.get("status")
    if status in _COMPLETED_CHANNEL_STATUSES:
        return True
    return status in {"failed", "partial"} and _attempts(channel) >= _MAX_ATTEMPTS


def _attempts(channel: Dict[str, Any]) -> int:
    try:
        return int(channel.get("attempts") or 0)
    except (TypeError, ValueError):
        return 0


def _channel_needs_attempt(channel: Dict[str, Any], now: datetime) -> bool:
    status = channel.get("status")
    if _channel_done(channel):
        return False
    if status not in {"failed", "partial"}:
        return True
    try:
        updated_at = datetime.fromisoformat(
            str(channel["updated_at"]).replace("Z", "+00:00")
        )
    except (KeyError, TypeError, ValueError):
        return True
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=timezone.utc)
    return now - updated_at >= _RETRY_DELAY


def channel_choices(reminder: Dict[str, Any], user: Dict[str, Any]) -> Dict[str, bool]:
    """Channels chosen on the reminder itself; channels it does not mention follow the
    user's notification preferences (as for reminders created before per-reminder choice)."""
    preferences = user.get("notification_preferences") or {}
    chosen = reminder.get("channels") if isinstance(reminder.get("channels"), dict) else {}
    return {
        name: bool(
            chosen[name]
            if name in chosen
            else preferences.get(name, DEFAULT_NOTIFICATION_PREFERENCES[name])
        )
        for name in _CHANNELS
    }


def notification_message(reminder: Dict[str, Any]) -> str:
    label = (reminder.get("document_label") or "Document").strip()
    parts = [f"{label}: deadline {reminder.get('deadline_date')}."]
    notes = (reminder.get("notes") or "").strip()
    if notes:
        parts.append(notes)
    return " ".join(parts)


def process_due_reminders() -> None:
    if not _process_lock.acquire(blocking=False):
        return
    try:
        now_iso = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        due_reminders = db.reminders.find_due_upcoming(now_iso)

        for rem in due_reminders:
            rem_id = rem["id"]
            remind_at = rem["remind_at"]
            claim_now = datetime.now(timezone.utc)
            if not db.reminders.claim(
                rem_id,
                _INSTANCE_ID,
                claim_now.isoformat().replace("+00:00", "Z"),
                (claim_now + timedelta(seconds=_CLAIM_SECONDS)).isoformat().replace("+00:00", "Z"),
            ):
                continue  # another backend instance is delivering this reminder
            try:
                user = db.users.find_by_id(rem["user_id"])
                if not user:
                    continue

                log = db.notification_logs.find_by_reminder(rem_id, remind_at) or {}
                preferences = channel_choices(rem, user)
                now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
                log_data = {
                    "id": log.get("id") or str(uuid.uuid4()),
                    "reminder_id": rem_id,
                    "user_id": user["id"],
                    "email": user["email"],
                    "scheduled_for": remind_at,
                    "sent_at": now,
                }
                now_datetime = datetime.fromisoformat(now.replace("Z", "+00:00"))
                channels = log.get("channels") or {}
                if not channels and log.get("delivery_status"):
                    legacy_status = log["delivery_status"]
                    if legacy_status not in _COMPLETED_CHANNEL_STATUSES | {"failed"}:
                        legacy_status = "legacy_completed"
                    legacy_note = log.get("delivery_note") or (
                        "Preserved legacy email delivery status."
                    )
                    db.notification_logs.update_channel(
                        log_data, "email", legacy_status, legacy_note
                    )
                    channels = {
                        "email": {
                            "status": legacy_status,
                            "note": legacy_note,
                        }
                    }

                in_app_channel = channels.get("in_app") or {}
                if _channel_needs_attempt(in_app_channel, now_datetime):
                    in_app_enabled = preferences.get(
                        "in_app", DEFAULT_NOTIFICATION_PREFERENCES["in_app"]
                    )
                    if in_app_enabled:
                        db.notifications.create_once(
                            {
                                "id": str(uuid.uuid4()),
                                "user_id": user["id"],
                                "reminder_id": rem_id,
                                "scheduled_for": remind_at,
                                "notification_type": "reminder_due",
                                "title": rem["title"],
                                "message": notification_message(rem),
                                "deadline_date": rem["deadline_date"],
                                "created_at": now,
                                "read_at": None,
                            }
                        )
                        status = "sent"
                        note = "Created in-app reminder notification."
                    else:
                        status = "disabled_by_preferences"
                        note = "In-app notification is turned off for this reminder."
                    db.notification_logs.update_channel(
                        log_data,
                        "in_app",
                        status,
                        note,
                        attempts=_attempts(in_app_channel) + 1,
                    )

                email_channel = channels.get("email") or {}
                if _channel_needs_attempt(email_channel, now_datetime):
                    if preferences.get(
                        "email", DEFAULT_NOTIFICATION_PREFERENCES["email"]
                    ):
                        try:
                            result = send_reminder_email(
                                to=user["email"],
                                full_name=user["full_name"],
                                title=rem["title"],
                                document_label=rem.get("document_label")
                                or "Official Document",
                                deadline_date=rem["deadline_date"],
                                notes=rem.get("notes") or "",
                            )
                        except Exception as exc:
                            logger.warning(
                                "Email reminder delivery failed for %s: %s",
                                rem_id,
                                exc,
                            )
                            result = {"status": "failed", "note": str(exc)}
                    else:
                        result = {
                            "status": "disabled_by_preferences",
                            "note": "Email is turned off for this reminder.",
                        }
                    db.notification_logs.update_channel(
                        log_data,
                        "email",
                        result["status"],
                        result["note"],
                        attempts=_attempts(email_channel) + 1,
                    )

                push_channel = channels.get("browser_push") or {}
                if _channel_needs_attempt(push_channel, now_datetime):
                    if preferences.get(
                        "browser_push",
                        DEFAULT_NOTIFICATION_PREFERENCES["browser_push"],
                    ):
                        already_sent = push_channel.get("sent_endpoints", [])
                        try:
                            push_result = send_reminder_push(
                                user, rem, already_sent=already_sent
                            )
                        except Exception as exc:
                            logger.warning(
                                "Browser push delivery failed for %s: %s",
                                rem_id,
                                exc,
                            )
                            push_result = {
                                "status": "failed",
                                "note": str(exc),
                                "sent_endpoints": already_sent,
                            }
                    else:
                        push_result = {
                            "status": "disabled_by_preferences",
                            "note": "Browser push is turned off for this reminder.",
                            "sent_endpoints": [],
                        }
                    db.notification_logs.update_channel(
                        log_data,
                        "browser_push",
                        push_result["status"],
                        push_result["note"],
                        sent_endpoints=push_result.get("sent_endpoints", []),
                        attempts=_attempts(push_channel) + 1,
                    )

                # Once every channel is finished, stop picking this reminder up.
                final_channels = (
                    db.notification_logs.find_by_reminder(rem_id, remind_at) or {}
                ).get("channels") or {}
                if all(
                    _channel_done(final_channels.get(name) or {}) for name in _CHANNELS
                ):
                    db.reminders.update_for_user(
                        rem_id, user["id"], {"notified_at": now}
                    )
            except Exception as exc:
                logger.warning(
                    "Could not process reminder %s; continuing with remaining due reminders: %s",
                    rem_id,
                    exc,
                )
            finally:
                db.reminders.release(rem_id, _INSTANCE_ID)
    except Exception as exc:
        logger.warning("APScheduler error processing due reminders: %s", exc)
    finally:
        _process_lock.release()


def start_reminder_scheduler() -> None:
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        return
    _scheduler = AsyncIOScheduler(timezone="Asia/Kolkata")
    _scheduler.add_job(
        process_due_reminders,
        trigger="interval",
        seconds=30,
        id="nagrikai_due_reminders_job",
        replace_existing=True,
        # First pass runs right away, but on the scheduler's worker thread: calling it
        # here would block startup (and the event loop) on slow SMTP sends.
        next_run_time=datetime.now(timezone.utc),
    )
    _scheduler.start()
    logger.info("Started APScheduler reminder service (timezone=Asia/Kolkata).")


def stop_reminder_scheduler() -> None:
    global _scheduler
    if _scheduler is not None and _scheduler.running:
        _scheduler.shutdown(wait=False)
        _scheduler = None
        logger.info("Stopped APScheduler reminder service.")
