from __future__ import annotations

import json
import logging
from typing import Any, Dict, Iterable

from requests.exceptions import RequestException

from app.config import get_settings
from app.database import db

logger = logging.getLogger("nagrikai.push")


def send_reminder_push(
    user: Dict[str, Any],
    reminder: Dict[str, Any],
    already_sent: Iterable[str] = (),
) -> Dict[str, Any]:
    settings = get_settings()
    if not settings.push_configured:
        return {
            "status": "not_configured",
            "note": "Browser push is not configured on this server.",
            "sent_endpoints": list(already_sent),
        }

    subscriptions = user.get("push_subscriptions") or []
    sent_endpoints = set(already_sent)
    pending = [
        subscription
        for subscription in subscriptions
        if subscription.get("endpoint") not in sent_endpoints
    ]
    if not pending:
        status = "sent" if sent_endpoints else "no_subscription"
        note = (
            "All active browser subscriptions were notified."
            if sent_endpoints
            else "No browser subscription is registered for this account."
        )
        return {
            "status": status,
            "note": note,
            "sent_endpoints": list(sent_endpoints),
        }

    from pywebpush import WebPushException, webpush

    notification = {
        "title": "NagrikAI reminder",
        "body": f"{reminder['title']} - due {reminder['deadline_date']}",
        "url": "./",
    }
    failed = 0
    expired = 0
    for subscription in pending:
        endpoint = subscription.get("endpoint", "")
        try:
            webpush(
                subscription_info=subscription,
                data=json.dumps(notification),
                vapid_private_key=settings.vapid_private_key,
                vapid_claims={"sub": settings.vapid_subject},
                ttl=86400,
                timeout=15,
            )
            sent_endpoints.add(endpoint)
        except (WebPushException, RequestException) as exc:
            response = getattr(exc, "response", None)
            response_status = getattr(response, "status_code", None)
            if response_status in (404, 410):
                try:
                    db.users.remove_push_subscription(user["id"], endpoint)
                    expired += 1
                except Exception as cleanup_error:
                    failed += 1
                    logger.warning(
                        "Could not remove expired push subscription for user %s: %s",
                        user.get("id"),
                        cleanup_error,
                    )
                continue
            failed += 1
            logger.warning(
                "Push delivery failed for user %s (HTTP %s).",
                user.get("id"),
                response_status or "unknown",
            )

    if failed:
        status = "partial" if sent_endpoints else "failed"
        note = f"Push delivery failed for {failed} subscription(s)."
    elif sent_endpoints:
        status = "sent"
        note = f"Push delivered; {expired} expired subscription(s) removed."
    else:
        status = "no_subscription"
        note = "No active browser subscriptions remain."
    return {
        "status": status,
        "note": note,
        "sent_endpoints": list(sent_endpoints),
    }
