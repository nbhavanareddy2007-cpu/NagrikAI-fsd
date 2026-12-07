from __future__ import annotations

from fastapi import APIRouter

from app.config import get_settings
from app.database import get_database_mode, get_database_name
from app.models.domain import SUPPORTED_LANGUAGES, SUPPORTED_STATES
from app.services.email_service import is_smtp_configured

router = APIRouter(tags=["System"])


@router.get("/api/health")
async def health_check():
    return {"status": "ok", "service": "nagrikai-fastapi"}


@router.get("/api/system/status")
async def get_system_status():
    settings = get_settings()
    return {
        "databaseMode": get_database_mode(),
        "databaseName": get_database_name(),
        "smtpConfigured": is_smtp_configured(),
        "pushConfigured": settings.push_configured,
        "vapidPublicKey": settings.vapid_public_key if settings.push_configured else "",
        "llmProvider": settings.llm_provider,
        "ocrProvider": settings.ocr_provider,
        "translationProvider": settings.translation_provider,
        "ttsProvider": settings.tts_provider,
        "supportedStates": list(SUPPORTED_STATES),
        "supportedLanguages": list(SUPPORTED_LANGUAGES),
    }
