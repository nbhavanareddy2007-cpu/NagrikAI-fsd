from __future__ import annotations

import logging
from typing import Dict

from fastapi import APIRouter, Depends, HTTPException

from app.models.domain import SUPPORTED_LANGUAGES
from app.schemas.document import SpeakRequest
from app.services.ai_service import generate_server_speech_audio
from app.services.llm_provider import AiServiceUnavailable, LlmConfigurationError
from app.services.security import get_current_user

router = APIRouter(prefix="/api/tts", tags=["Text-to-Speech (Extensible Hook)"])
logger = logging.getLogger("nagrikai.tts")


def _error(status_code: int, code: str, message: str) -> HTTPException:
    # A code lets the voice panel show a specific, translated reason.
    return HTTPException(status_code=status_code, detail={"message": message, "code": code})


@router.post("/speak")
def speak_text(
    payload: SpeakRequest,
    _current_user: Dict[str, str] = Depends(get_current_user),
):
    if not payload.text or not payload.text.strip():
        raise HTTPException(
            status_code=400, detail="Text for voice narration is required."
        )
    if payload.language not in SUPPORTED_LANGUAGES:
        # Never read a Kannada text with English instructions (or the other way round).
        raise _error(400, "tts_language_unsupported", "Unsupported language for voice narration.")
    try:
        return generate_server_speech_audio(payload.text.strip(), payload.language)
    except NotImplementedError as exc:
        raise _error(501, "tts_disabled", str(exc)) from exc
    except ValueError as exc:
        raise _error(400, "tts_text_too_long", str(exc)) from exc
    except LlmConfigurationError as exc:
        logger.error("Voice generation setup problem (%s): %s", exc.code, exc)
        raise _error(503, exc.code, str(exc)) from exc
    except AiServiceUnavailable as exc:
        logger.warning("Voice generation unavailable (%s): %s", exc.code, exc)
        raise _error(503, exc.code, "Voice could not be generated right now. Please try again.") from exc
    except Exception as exc:
        logger.exception("Voice generation failed.")
        raise _error(500, "tts_failed", "Voice generation failed.") from exc
