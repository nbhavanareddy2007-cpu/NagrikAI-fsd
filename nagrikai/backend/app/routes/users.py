from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Dict
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, HTTPException

from app.config import get_settings
from app.database import db
from app.models.domain import SUPPORTED_LANGUAGES, SUPPORTED_STATES
from app.routes.auth import sanitize_user
from app.schemas.auth import (
    DeletePushSubscriptionRequest,
    UpdateLanguageRequest,
    UpdateNotificationPreferencesRequest,
    UpdatePasswordRequest,
    UpdateProfileRequest,
    PushSubscriptionRequest,
)
from app.services.security import get_current_user, hash_secret, sign_jwt, verify_secret

router = APIRouter(prefix="/api/users", tags=["Users"])


def _validate_push_endpoint(endpoint: str) -> None:
    try:
        parsed = urlsplit(endpoint)
        hostname = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError:
        raise HTTPException(
            status_code=400, detail="Invalid browser push subscription endpoint."
        )
    allowed_host = (
        hostname == "fcm.googleapis.com"
        or hostname.endswith(".fcm.googleapis.com")
        or hostname == "updates.push.services.mozilla.com"
        or hostname == "web.push.apple.com"
        or hostname.endswith(".push.apple.com")
        or hostname.endswith(".notify.windows.com")
    )
    if (
        parsed.scheme != "https"
        or not allowed_host
        or parsed.username
        or parsed.password
        or port not in (None, 443)
    ):
        raise HTTPException(
            status_code=400, detail="Invalid browser push subscription endpoint."
        )


@router.get("/me")
def get_profile(current_user: Dict[str, str] = Depends(get_current_user)):
    user = db.users.find_by_id(current_user["id"])
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"user": sanitize_user(user)}


@router.put("/me")
def update_profile(
    payload: UpdateProfileRequest,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    patch: Dict[str, str] = {
        "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    }
    if payload.full_name is not None:
        if len(payload.full_name.strip()) < 2:
            raise HTTPException(
                status_code=400, detail="Full name must be at least 2 characters long."
            )
        patch["full_name"] = payload.full_name.strip()
    if payload.preferred_state is not None:
        if payload.preferred_state not in SUPPORTED_STATES:
            raise HTTPException(status_code=400, detail="Select a supported state.")
        patch["preferred_state"] = payload.preferred_state

    updated = db.users.update_by_id(current_user["id"], patch)
    if not updated:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"user": sanitize_user(updated)}


@router.put("/me/language")
def update_language(
    payload: UpdateLanguageRequest,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    if payload.preferred_language not in SUPPORTED_LANGUAGES:
        raise HTTPException(status_code=400, detail="Unsupported language selected.")

    updated = db.users.update_by_id(
        current_user["id"],
        {
            "preferred_language": payload.preferred_language,
            "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    )
    if not updated:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"user": sanitize_user(updated)}


@router.put("/me/notification-preferences")
def update_notification_preferences(
    payload: UpdateNotificationPreferencesRequest,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    if payload.browser_push:
        if not get_settings().push_configured:
            raise HTTPException(
                status_code=503,
                detail="Browser push is not configured on this server.",
            )
        user = db.users.find_by_id(current_user["id"])
        if not user:
            raise HTTPException(status_code=404, detail="User not found.")
        if not user.get("push_subscriptions"):
            raise HTTPException(
                status_code=400,
                detail="Enable browser notifications on this device first.",
            )
    updated = db.users.update_by_id(
        current_user["id"],
        {
            "notification_preferences": {
                "in_app": payload.in_app,
                "email": payload.email,
                "browser_push": payload.browser_push,
            },
            "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    )
    if not updated:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"user": sanitize_user(updated)}


@router.post("/me/push-subscriptions", status_code=201)
def save_push_subscription(
    payload: PushSubscriptionRequest,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    settings = get_settings()
    if not settings.push_configured:
        raise HTTPException(
            status_code=503, detail="Browser push is not configured on this server."
        )
    _validate_push_endpoint(payload.endpoint)
    if not payload.keys.get("p256dh") or not payload.keys.get("auth"):
        raise HTTPException(
            status_code=400, detail="Push subscription encryption keys are required."
        )
    if any(len(payload.keys[name]) > 512 for name in ("p256dh", "auth")):
        raise HTTPException(status_code=400, detail="Invalid push subscription keys.")
    updated = db.users.add_push_subscription(
        current_user["id"],
        {
            "endpoint": payload.endpoint,
            "keys": {
                "p256dh": payload.keys["p256dh"],
                "auth": payload.keys["auth"],
            },
        },
    )
    if not updated:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"message": "Browser push subscription saved."}


@router.delete("/me/push-subscriptions")
def remove_push_subscription(
    payload: DeletePushSubscriptionRequest,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    _validate_push_endpoint(payload.endpoint)
    updated = db.users.remove_push_subscription(
        current_user["id"], payload.endpoint
    )
    if not updated:
        raise HTTPException(status_code=404, detail="User not found.")
    return {"message": "Browser push subscription removed."}


@router.put("/me/password")
def update_password(
    payload: UpdatePasswordRequest,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    if not payload.current_password or not payload.new_password:
        raise HTTPException(
            status_code=400, detail="Current password and new password are required."
        )
    if len(payload.new_password) < 8:
        raise HTTPException(
            status_code=400, detail="New password must be at least 8 characters long."
        )
    if payload.new_password != payload.confirm_password:
        raise HTTPException(
            status_code=400, detail="New password and confirmation do not match."
        )

    user = db.users.find_by_id(current_user["id"])
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    if not verify_secret(payload.current_password, user["password_hash"]):
        raise HTTPException(status_code=400, detail="Current password is incorrect.")

    db.users.update_by_id(
        user["id"],
        {
            "password_hash": hash_secret(payload.new_password),
            # Signs out every other session; this one gets a fresh token below.
            "password_changed_at": int(time.time()),
            "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    )
    return {
        "message": "Password updated successfully.",
        "token": sign_jwt(user["id"], user["email"]),
    }
