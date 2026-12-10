from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

from fastapi import APIRouter, HTTPException, status
from pymongo.errors import DuplicateKeyError

from app.config import get_settings
from app.database import db
from app.models.domain import DEFAULT_NOTIFICATION_PREFERENCES, SUPPORTED_LANGUAGES
from app.schemas.auth import (
    LoginRequest,
    PasswordResetRequest,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    VerifyEmailRequest,
)
from app.services.email_service import is_smtp_configured, send_auth_code_email
from app.services.security import hash_secret, is_valid_email, sign_jwt, verify_secret

router = APIRouter(prefix="/api/auth", tags=["Authentication"])
logger = logging.getLogger("nagrikai.auth")

_CODE_RE = re.compile(r"^\d{6}$")
_CODE_TTL = timedelta(minutes=15)
_CODE_RESEND_DELAY = timedelta(seconds=60)
_MAX_CODE_ATTEMPTS = 5
_LOGIN_WINDOW_SECONDS = 15 * 60
_MAX_LOGIN_FAILURES = 5

# shortcut: per-process memory, so each worker counts separately and a restart resets it;
# move to the database if the app runs on several workers.
_login_failures: Dict[str, List[float]] = {}
_login_lock = threading.Lock()


def _recent_login_failures(email: str) -> List[float]:
    cutoff = time.monotonic() - _LOGIN_WINDOW_SECONDS
    with _login_lock:
        recent = [t for t in _login_failures.get(email, []) if t > cutoff]
        _login_failures[email] = recent
        return recent


def _record_login_failure(email: str) -> None:
    with _login_lock:
        _login_failures.setdefault(email, []).append(time.monotonic())


def _clear_login_failures(email: str) -> None:
    with _login_lock:
        _login_failures.pop(email, None)


def sanitize_user(user: Dict[str, Any]) -> Dict[str, Any]:
    preferences = user.get("notification_preferences") or {}
    return {
        "id": user["id"],
        "full_name": user["full_name"],
        "email": user["email"],
        "is_verified": bool(user.get("is_verified", True)),
        "preferred_language": user.get("preferred_language", "English"),
        "preferred_state": user.get("preferred_state", "Karnataka"),
        "notification_preferences": {
            key: bool(
                preferences.get(key, DEFAULT_NOTIFICATION_PREFERENCES[key])
            )
            for key in DEFAULT_NOTIFICATION_PREFERENCES
        },
        "created_at": user["created_at"],
    }


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _timestamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _code_digest(email: str, purpose: str, code: str) -> str:
    secret = get_settings().jwt_secret.encode("utf-8")
    message = f"{email}:{purpose}:{code}".encode("utf-8")
    return hmac.new(secret, message, hashlib.sha256).hexdigest()


def _issue_auth_code(user: Dict[str, Any], purpose: str) -> None:
    now = _utc_now()
    code = f"{secrets.randbelow(1_000_000):06d}"
    db.email_verifications.upsert(
        {
            "email": user["email"],
            "purpose": purpose,
            "code_hash": _code_digest(user["email"], purpose, code),
            "attempts": 0,
            "created_at": _timestamp(now),
            "expires_at": _timestamp(now + _CODE_TTL),
        }
    )
    try:
        send_auth_code_email(
            user["email"], user.get("full_name") or "NagrikAI user", code, purpose
        )
    except RuntimeError:
        db.email_verifications.delete(user["email"], purpose)
        raise


def _validate_auth_code(email: str, purpose: str, code: str) -> bool:
    # Each check uses up an attempt first, atomically, so parallel guesses
    # can't get past the limit.
    record = db.email_verifications.consume_attempt(email, purpose, _MAX_CODE_ATTEMPTS)
    if not record:
        return False
    try:
        expires_at = datetime.fromisoformat(
            str(record["expires_at"]).replace("Z", "+00:00")
        )
    except (KeyError, TypeError, ValueError):
        db.email_verifications.delete(email, purpose)
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= _utc_now():
        db.email_verifications.delete(email, purpose)
        return False
    return hmac.compare_digest(
        str(record.get("code_hash") or ""), _code_digest(email, purpose, code)
    )


def _is_resend_rate_limited(email: str, purpose: str) -> bool:
    previous = db.email_verifications.find_latest(email, purpose)
    if not previous:
        return False
    try:
        created_at = datetime.fromisoformat(
            str(previous["created_at"]).replace("Z", "+00:00")
        )
    except (KeyError, TypeError, ValueError):
        logger.warning("Stored email authentication timestamp is invalid.")
        return False
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return _utc_now() - created_at < _CODE_RESEND_DELAY


def _is_stale_unverified(user: Dict[str, Any]) -> bool:
    """An unverified account whose signup code has had time to expire."""
    if user.get("is_verified", True):
        return False
    try:
        created_at = datetime.fromisoformat(
            str(user.get("created_at")).replace("Z", "+00:00")
        )
    except (TypeError, ValueError):
        return True
    if created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    return _utc_now() - created_at > _CODE_TTL


def _has_live_code(email: str, purpose: str) -> bool:
    """A code was emailed for this purpose and has not expired yet."""
    record = db.email_verifications.find_latest(email, purpose)
    if not record:
        return False
    try:
        expires_at = datetime.fromisoformat(str(record["expires_at"]).replace("Z", "+00:00"))
    except (KeyError, TypeError, ValueError):
        return False
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    return expires_at > _utc_now()


def _can_replace_signup(user: Dict[str, Any]) -> bool:
    """An unverified signup that nobody can finish any more: its code expired, or was
    never delivered. Signing up again replaces it, so an email is never stuck. Safe:
    the new signup still has to prove the inbox with a fresh code."""
    if user.get("is_verified", True):
        return False
    return _is_stale_unverified(user) or not _has_live_code(user["email"], "email_verification")


def _require_smtp() -> None:
    if not is_smtp_configured():
        logger.error("Email codes cannot be sent: SMTP_HOST, SMTP_USER and SMTP_PASS must all be set.")
        raise HTTPException(
            status_code=503,
            detail={
                "message": "Email delivery is not configured. Please contact the administrator.",
                "code": "email_not_configured",
            },
        )


def _delivery_failed(exc: Exception) -> HTTPException:
    return HTTPException(status_code=503, detail={"message": str(exc), "code": "email_delivery_failed"})


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest):
    if len(payload.full_name.strip()) < 2:
        raise HTTPException(
            status_code=400,
            detail="Please enter your full name (at least 2 characters).",
        )
    if not is_valid_email(payload.email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if len(payload.password) < 8:
        raise HTTPException(
            status_code=400, detail="Password must be at least 8 characters long."
        )
    if payload.password != payload.confirm_password:
        raise HTTPException(
            status_code=400, detail="Password and Confirm Password do not match."
        )

    normalized_email = payload.email.strip().lower()
    existing = db.users.find_by_email(normalized_email)
    if existing and existing.get("is_verified", True):
        raise HTTPException(
            status_code=409,
            detail="An account with this email already exists. Please log in.",
        )
    if existing and not _can_replace_signup(existing):
        # Signed up moments ago and a code is on its way: finish that verification.
        raise HTTPException(
            status_code=409,
            detail={
                "message": "This email is waiting for verification. Enter the code we sent, or request a new one.",
                "code": "email_unverified",
            },
        )
    _require_smtp()

    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    chosen_lang = (
        payload.preferred_language
        if payload.preferred_language in SUPPORTED_LANGUAGES
        else "English"
    )

    new_user = {
        "id": str(uuid.uuid4()),
        "full_name": payload.full_name.strip(),
        "email": normalized_email,
        "password_hash": hash_secret(payload.password),
        "is_verified": False,
        "preferred_language": chosen_lang,
        "preferred_state": "Karnataka",
        "created_at": now,
        "updated_at": now,
    }
    if existing:
        # Replace an abandoned signup, so nobody can block an email by never verifying it.
        new_user["id"] = existing["id"]
        db.users.update_by_id(existing["id"], new_user)
    else:
        try:
            db.users.insert(new_user)
        except (DuplicateKeyError, ValueError) as exc:
            # Another signup for this email won the race.
            raise HTTPException(
                status_code=409,
                detail="An account with this email already exists. Please log in.",
            ) from exc
    try:
        _issue_auth_code(new_user, "email_verification")
    except RuntimeError as exc:
        raise _delivery_failed(exc) from exc
    return {
        "message": "Account created. Check your email for the verification code.",
    }


@router.post("/verify-email")
def verify_email(payload: VerifyEmailRequest):
    normalized_email = payload.email.strip().lower()
    if not is_valid_email(normalized_email) or not _CODE_RE.fullmatch(
        payload.verification_code
    ):
        raise HTTPException(status_code=400, detail="Enter a valid email and 6-digit code.")
    user = db.users.find_by_email(normalized_email)
    if (
        not user
        or user.get("is_verified", True)
        or not _validate_auth_code(
            normalized_email, "email_verification", payload.verification_code
        )
    ):
        raise HTTPException(
            status_code=400, detail="The verification code is invalid or expired."
        )

    updated_user = db.users.update_by_id(
        user["id"],
        {"is_verified": True, "updated_at": _timestamp(_utc_now())},
    ) or {**user, "is_verified": True}
    db.email_verifications.delete(normalized_email, "email_verification")
    token = sign_jwt(updated_user["id"], updated_user["email"])
    return {
        "message": "Email verified successfully.",
        "token": token,
        "user": sanitize_user(updated_user),
    }


@router.post("/resend-verification")
def resend_verification(payload: ResendVerificationRequest):
    normalized_email = payload.email.strip().lower()
    if not is_valid_email(normalized_email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    _require_smtp()
    user = db.users.find_by_email(normalized_email)
    if user and not user.get("is_verified", True):
        if _is_resend_rate_limited(normalized_email, "email_verification"):
            return {
                "message": "If eligible, a verification code will be sent by email."
            }
        try:
            _issue_auth_code(user, "email_verification")
        except RuntimeError as exc:
            raise _delivery_failed(exc) from exc
    return {"message": "If eligible, a verification code will be sent by email."}


@router.post("/login")
def login(payload: LoginRequest):
    if not is_valid_email(payload.email) or not payload.password:
        raise HTTPException(
            status_code=400, detail="Please enter a valid email address and password."
        )

    normalized_email = payload.email.strip().lower()
    if len(_recent_login_failures(normalized_email)) >= _MAX_LOGIN_FAILURES:
        raise HTTPException(
            status_code=429,
            detail="Too many failed sign-in attempts. Please wait 15 minutes or reset your password.",
        )
    user = db.users.find_by_email(normalized_email)
    if not user or not verify_secret(payload.password, user["password_hash"]):
        _record_login_failure(normalized_email)
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    # The right password ends the failure streak.
    _clear_login_failures(normalized_email)
    if not user.get("is_verified", True):
        raise HTTPException(
            status_code=403,
            detail="Please verify your email before signing in.",
        )

    token = sign_jwt(user["id"], user["email"])
    return {"token": token, "user": sanitize_user(user)}


@router.post("/request-password-reset")
def request_password_reset(payload: PasswordResetRequest):
    normalized_email = payload.email.strip().lower()
    if not is_valid_email(normalized_email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    _require_smtp()
    user = db.users.find_by_email(normalized_email)
    if user and not _is_resend_rate_limited(normalized_email, "password_reset"):
        try:
            _issue_auth_code(user, "password_reset")
        except RuntimeError as exc:
            raise _delivery_failed(exc) from exc
    return {"message": "If an account exists for this email, a reset code has been sent."}


@router.post("/reset-password")
def reset_password(payload: ResetPasswordRequest):
    if not is_valid_email(payload.email):
        raise HTTPException(status_code=400, detail="Please enter a valid email address.")
    if len(payload.new_password) < 8:
        raise HTTPException(
            status_code=400, detail="New password must be at least 8 characters long."
        )
    if (
        payload.confirm_password is not None
        and payload.new_password != payload.confirm_password
    ):
        raise HTTPException(
            status_code=400, detail="New password and confirmation do not match."
        )

    normalized_email = payload.email.strip().lower()
    if not _CODE_RE.fullmatch(payload.verification_code):
        raise HTTPException(status_code=400, detail="The reset code is invalid or expired.")
    user = db.users.find_by_email(normalized_email)
    if (
        not user
        or not _validate_auth_code(
            normalized_email, "password_reset", payload.verification_code
        )
    ):
        raise HTTPException(
            status_code=400, detail="The reset code is invalid or expired."
        )

    new_hash = hash_secret(payload.new_password)
    db.users.update_by_id(
        user["id"],
        {
            "password_hash": new_hash,
            # Signs out every session issued before the reset.
            "password_changed_at": int(time.time()),
            "updated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        },
    )
    db.email_verifications.delete(normalized_email, "password_reset")
    # The lockout message tells users to reset their password, so a reset must lift it.
    _clear_login_failures(normalized_email)
    return {"message": "Password updated successfully. You can now log in."}
