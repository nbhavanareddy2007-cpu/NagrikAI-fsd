from __future__ import annotations

import logging
from typing import Dict

from fastapi import APIRouter, Depends, HTTPException

from app.models.domain import SUPPORTED_LANGUAGES
from app.schemas.document import SpeakRequest
from app.services.ai_service import generate_server_speech_audio
from app.services.security import get_current_user

router = APIRouter(prefix="/api/tts", tags=["Text-to-Speech (Extensible Hook)"])
logger = logging.getLogger("nagrikai.tts")


@router.post("/speak")
def speak_text(
    payload: SpeakRequest,
    _current_user: Dict[str, str] = Depends(get_current_user),
):
    if not payload.text or not payload.text.strip():
        raise HTTPException(
            status_code=400, detail="Text for voice narration is required."
        )
    target_lang = (
        payload.language if payload.language in SUPPORTED_LANGUAGES else "English"
    )
    try:
        return generate_server_speech_audio(payload.text.strip(), target_lang)
    except NotImplementedError as exc:
        raise HTTPException(status_code=501, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Voice generation failed.")
        raise HTTPException(status_code=500, detail="Voice generation failed.") from exc
