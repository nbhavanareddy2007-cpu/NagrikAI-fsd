from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from fastapi import APIRouter, Depends, HTTPException, status

from app.database import db
from app.models.domain import REMINDER_OFFSETS
from app.schemas.reminder import CreateReminderRequest, ReminderChannels, UpdateReminderRequest
from app.services.reminder_service import channel_choices
from app.services.security import get_current_user
from app.utils.date_parser import (
    compute_remind_at_iso,
    is_validated_actionable_deadline,
    parse_document_date,
    resolve_deadline_iso_date,
)

router = APIRouter(prefix="/api/reminders", tags=["Reminders"])

_PAST_REMINDER_MESSAGE = (
    "That reminder time has already passed. Choose a later deadline or reminder timing."
)


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _is_in_past(remind_at_iso: str) -> bool:
    remind_at = datetime.fromisoformat(remind_at_iso.replace("Z", "+00:00"))
    return remind_at <= _utc_now()


def _resolve_channels(
    requested: Optional[ReminderChannels], base: Dict[str, bool]
) -> Dict[str, bool]:
    """Channels for a reminder: the request's choices over `base`, at least one on."""
    channels = dict(base)
    if requested is not None:
        channels.update(
            {name: value for name, value in requested.model_dump().items() if value is not None}
        )
    if not any(channels.values()):
        raise HTTPException(
            status_code=400, detail="Choose at least one way to be notified for this reminder."
        )
    return channels


def _account_channels(user_id: str) -> Dict[str, bool]:
    user = db.users.find_by_id(user_id) or {}
    return channel_choices({}, user)


def _public_reminder(reminder: Dict[str, Any], delivery: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """The reminder as the frontend sees it: no scheduler bookkeeping, plus how each
    channel was delivered for its current time."""
    item = {k: v for k, v in reminder.items() if k not in ("claim_owner", "claim_until")}
    item["delivery"] = delivery.get(f"{reminder.get('id')}|{reminder.get('remind_at')}", {})
    return item


@router.post("", status_code=status.HTTP_201_CREATED)
def create_reminder(
    payload: CreateReminderRequest,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    if not payload.title or len(payload.title.strip()) < 2:
        raise HTTPException(status_code=400, detail="Reminder title is required.")
    if not payload.deadline_date:
        raise HTTPException(status_code=400, detail="Deadline date is required.")
    if parse_document_date(payload.deadline_date) != payload.deadline_date:
        raise HTTPException(status_code=400, detail="Enter a valid reminder date.")

    source_date_index = None
    if payload.analysis_id:
        analysis = db.analyses.find_by_id_for_user(
            payload.analysis_id, current_user["id"]
        )
        if not analysis:
            raise HTTPException(status_code=404, detail="Analysis record not found.")
        dates = analysis.get("important_dates") or []
        if payload.date_index is None or not 0 <= payload.date_index < len(dates):
            raise HTTPException(
                status_code=400,
                detail="Select a valid actionable deadline from the analysis.",
            )
        date_item = dates[payload.date_index]
        if not is_validated_actionable_deadline(date_item):
            raise HTTPException(
                status_code=400,
                detail="A reminder can only be created from a confirmed actionable deadline.",
            )
        if resolve_deadline_iso_date(date_item) != payload.deadline_date:
            raise HTTPException(
                status_code=400,
                detail="The reminder date must match the selected document deadline.",
            )
        source_date_index = payload.date_index
        if any(
            reminder.get("analysis_id") == payload.analysis_id
            and reminder.get("source_date_index") == source_date_index
            for reminder in db.reminders.list_by_user(current_user["id"])
        ):
            raise HTTPException(
                status_code=409,
                detail="A reminder already exists for this document deadline.",
            )

    valid_offset = (
        payload.offset_type
        if payload.offset_type is not None
        else "one_day_before"
    )
    if valid_offset not in REMINDER_OFFSETS:
        raise HTTPException(status_code=400, detail="Select a valid reminder timing.")
    try:
        remind_at = compute_remind_at_iso(
            payload.deadline_date, valid_offset, payload.custom_datetime
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    # A past time would fire within seconds; automatic reminders skip these too.
    if _is_in_past(remind_at):
        raise HTTPException(status_code=400, detail=_PAST_REMINDER_MESSAGE)
    # Stored explicitly, so the reminder later notifies exactly as the user chose now.
    channels = _resolve_channels(payload.channels, _account_channels(current_user["id"]))
    now = _utc_now().isoformat().replace("+00:00", "Z")

    record = {
        "id": str(uuid.uuid4()),
        "user_id": current_user["id"],
        "analysis_id": payload.analysis_id or None,
        "source_date_index": source_date_index,
        "title": payload.title.strip(),
        "notes": (payload.notes or "").strip(),
        "document_label": (payload.document_label or "Government Document").strip(),
        "deadline_date": payload.deadline_date,
        "remind_at": remind_at,
        "offset_type": valid_offset,
        "channels": channels,
        "timezone": "Asia/Kolkata",
        "status": "upcoming",
        "completed_at": None,
        "created_at": now,
        "updated_at": now,
    }
    db.reminders.insert(record)
    # The scheduler picks up due reminders within 30 seconds; running it here
    # would process every user's reminders inside this one request.
    return {"reminder": _public_reminder(record, {})}


@router.get("")
def list_reminders(current_user: Dict[str, str] = Depends(get_current_user)):
    reminders = db.reminders.list_by_user(current_user["id"])
    delivery = db.notification_logs.channels_by_reminder(current_user["id"])
    logs = db.notification_logs.list_by_user(current_user["id"])
    return {
        "reminders": [_public_reminder(r, delivery) for r in reminders],
        "notification_logs": logs,
    }


@router.put("/{reminder_id}")
def update_reminder(
    reminder_id: str,
    payload: UpdateReminderRequest,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    existing = db.reminders.find_by_id_for_user(reminder_id, current_user["id"])
    if not existing:
        raise HTTPException(status_code=404, detail="Reminder not found.")

    next_title = existing["title"]
    if payload.title is not None:
        next_title = payload.title.strip()
        if len(next_title) < 2:
            raise HTTPException(status_code=400, detail="Reminder title is required.")
    next_label = existing.get("document_label") or "Government Document"
    if payload.document_label is not None and payload.document_label.strip():
        next_label = payload.document_label.strip()

    next_deadline = payload.deadline_date or existing["deadline_date"]
    if parse_document_date(next_deadline) != next_deadline:
        raise HTTPException(status_code=400, detail="Enter a valid reminder date.")
    if (
        existing.get("analysis_id")
        and existing.get("source_date_index") is not None
        and next_deadline != existing["deadline_date"]
    ):
        raise HTTPException(
            status_code=400,
            detail="The reminder date must match the selected document deadline.",
        )
    next_offset = (
        payload.offset_type
        if payload.offset_type is not None
        else existing["offset_type"]
    )
    if next_offset not in REMINDER_OFFSETS:
        raise HTTPException(status_code=400, detail="Select a valid reminder timing.")
    if (
        next_offset == "custom"
        and not payload.custom_datetime
        and next_deadline == existing["deadline_date"]
        and next_offset == existing["offset_type"]
    ):
        remind_at = existing["remind_at"]
    else:
        try:
            remind_at = compute_remind_at_iso(
                next_deadline, next_offset, payload.custom_datetime
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    remind_at_changed = remind_at != existing.get("remind_at")
    # Only a changed time is checked, so old reminders can still be renamed.
    if remind_at_changed and _is_in_past(remind_at):
        raise HTTPException(status_code=400, detail=_PAST_REMINDER_MESSAGE)
    # A new time means a new notification is due.
    notified_at = None if remind_at_changed else existing.get("notified_at")
    base_channels = (
        existing["channels"]
        if isinstance(existing.get("channels"), dict)
        else _account_channels(current_user["id"])
    )
    channels = _resolve_channels(payload.channels, base_channels)

    updated = db.reminders.update_for_user(
        reminder_id,
        current_user["id"],
        {
            "title": next_title,
            "document_label": next_label,
            "notes": (
                payload.notes.strip()
                if payload.notes is not None
                else existing.get("notes", "")
            ),
            "deadline_date": next_deadline,
            "offset_type": next_offset,
            "channels": channels,
            "remind_at": remind_at,
            # A new time means a new notification is due.
            "notified_at": notified_at,
            "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    )
    return {"reminder": _public_reminder(updated, {}) if updated else updated}


@router.patch("/{reminder_id}/complete")
def toggle_complete_reminder(
    reminder_id: str,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    existing = db.reminders.find_by_id_for_user(reminder_id, current_user["id"])
    if not existing:
        raise HTTPException(status_code=404, detail="Reminder not found.")

    next_status = "upcoming" if existing.get("status") == "completed" else "completed"
    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    updated = db.reminders.update_for_user(
        reminder_id,
        current_user["id"],
        {
            "status": next_status,
            "completed_at": now if next_status == "completed" else None,
            "updated_at": now,
        },
    )
    return {"reminder": updated}


@router.delete("/{reminder_id}")
def delete_reminder(
    reminder_id: str,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    deleted = db.reminders.delete_for_user(reminder_id, current_user["id"])
    if not deleted:
        raise HTTPException(status_code=404, detail="Reminder not found.")
    return {"message": "Reminder deleted."}
