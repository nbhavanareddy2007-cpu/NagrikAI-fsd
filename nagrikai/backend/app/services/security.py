from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Dict

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.config import get_settings
from app.database import db

_bearer_scheme = HTTPBearer(auto_error=False)
_EMAIL_RE = re.compile(r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$")
_AADHAAR_RE = re.compile(r"\b(\d{4})[\s-]?(\d{4})[\s-]?(\d{4})\b")
_PAN_RE = re.compile(r"\b([A-Z]{5})(\d{4})([A-Z])\b")
_BANK_RE = re.compile(r"\b\d{7,14}(\d{4})\b")


def is_valid_email(email: str) -> bool:
    return bool(email and _EMAIL_RE.match(email.strip()))


def hash_secret(plain: str) -> str:
    salt = bcrypt.gensalt(rounds=10)
    return bcrypt.hashpw(plain.encode("utf-8"), salt).decode("utf-8")


def verify_secret(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def sign_jwt(user_id: str, email: str) -> str:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "email": email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=settings.jwt_expire_days)).timestamp()),
    }
    return jwt.encode(payload, settings.jwt_secret, algorithm=settings.jwt_algorithm)


def verify_jwt(token: str) -> Dict[str, str]:
    settings = get_settings()
    decoded = jwt.decode(
        token,
        settings.jwt_secret,
        algorithms=[settings.jwt_algorithm],
    )
    sub = decoded.get("sub")
    email = decoded.get("email")
    if not sub or not email:
        raise ValueError("Invalid authentication token payload.")
    return {"id": str(sub), "email": str(email), "iat": int(decoded.get("iat") or 0)}


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
) -> Dict[str, str]:
    if not credentials or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required. Please log in.",
        )
    expired = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Your session has expired or is invalid. Please log in again.",
    )
    try:
        claims = verify_jwt(credentials.credentials.strip())
    except Exception:
        raise expired
    user = db.users.find_by_id(claims["id"])
    # Tokens issued before the last password change are no longer valid.
    if not user or claims["iat"] < int(user.get("password_changed_at") or 0):
        raise expired
    return {"id": claims["id"], "email": claims["email"]}


def mask_sensitive_identifiers(text: str) -> str:
    """
    Masks Aadhaar (12-digit), PAN, and long bank account numbers before
    returning or saving structured analysis results in History.
    """
    if not text:
        return text
    masked = _AADHAAR_RE.sub(r"XXXX-XXXX-\3", text)
    masked = _PAN_RE.sub(r"XXXXX\2\3", masked)
    masked = _BANK_RE.sub(r"XXXXXXX\1", masked)
    return masked
