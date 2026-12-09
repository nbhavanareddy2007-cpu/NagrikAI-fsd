from __future__ import annotations

from datetime import datetime, timezone
from typing import Dict

from fastapi import APIRouter, Depends, HTTPException

from app.database import db
from app.services.security import get_current_user

router = APIRouter(prefix="/api/notifications", tags=["Notifications"])


def _read_timestamp() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


@router.get("")
def list_notifications(current_user: Dict[str, str] = Depends(get_current_user)):
    items = db.notifications.list_by_user(current_user["id"])
    return {
        "notifications": items,
        # Counted in the database: the list shows only the newest 50.
        "unread_count": db.notifications.count_unread(current_user["id"]),
    }


@router.patch("/{notification_id}/read")
def mark_notification_read(
    notification_id: str,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    updated = db.notifications.mark_read_for_user(
        notification_id, current_user["id"], _read_timestamp()
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Notification not found.")
    return {"notification": updated}


@router.patch("/read-all")
def mark_all_notifications_read(
    current_user: Dict[str, str] = Depends(get_current_user),
):
    updated_count = db.notifications.mark_all_read_for_user(
        current_user["id"], _read_timestamp()
    )
    return {"updated_count": updated_count}
