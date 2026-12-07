from __future__ import annotations

from typing import Dict, Optional
from pydantic import BaseModel, Field


class RegisterRequest(BaseModel):
    full_name: str = Field(..., min_length=1)
    email: str = Field(..., min_length=3)
    password: str = Field(..., min_length=1)
    confirm_password: str = Field(..., min_length=1)
    preferred_language: Optional[str] = "English"


class LoginRequest(BaseModel):
    email: str
    password: str


class VerifyEmailRequest(BaseModel):
    email: str
    verification_code: str


class ResendVerificationRequest(BaseModel):
    email: str


class PasswordResetRequest(BaseModel):
    email: str


class ResetPasswordRequest(BaseModel):
    email: str
    verification_code: str
    new_password: str
    confirm_password: Optional[str] = None


class UpdateProfileRequest(BaseModel):
    full_name: Optional[str] = None
    preferred_state: Optional[str] = None


class UpdateNotificationPreferencesRequest(BaseModel):
    in_app: bool
    email: bool
    browser_push: bool


class PushSubscriptionRequest(BaseModel):
    endpoint: str = Field(..., min_length=1, max_length=2048)
    keys: Dict[str, str]


class DeletePushSubscriptionRequest(BaseModel):
    endpoint: str = Field(..., min_length=1, max_length=2048)


class UpdateLanguageRequest(BaseModel):
    preferred_language: str


class UpdatePasswordRequest(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str


class UserPublic(BaseModel):
    id: str
    full_name: str
    email: str
    is_verified: bool
    preferred_language: str
    preferred_state: str
    created_at: str
