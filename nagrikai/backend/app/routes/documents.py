from __future__ import annotations

import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)

from app.config import get_settings
from app.database import db
from app.models.domain import SUPPORTED_LANGUAGES, SUPPORTED_STATES
from app.schemas.document import AskQuestionRequest, TranslateAnalysisRequest
from app.services.ai_service import analyze_document_pipeline, answer_document_question
from app.services.llm_provider import LlmConfigurationError
from app.services.ocr_service import extract_and_validate_document
from app.services.security import get_current_user
from app.services.translation_service import translate_stored_analysis

router = APIRouter(tags=["Documents & Analysis"])
logger = logging.getLogger("nagrikai.documents")

# Stored alongside an analysis, never sent to the browser.
_PRIVATE_KEYS = ("source", "translations")


def _public(record: Dict[str, Any]) -> Dict[str, Any]:
    return {k: v for k, v in record.items() if k not in _PRIVATE_KEYS}


def _translated_view(record: Dict[str, Any], language: str) -> Dict[str, Any]:
    """Translate from the original analysis (never from an earlier translation)."""
    source = record.get("source") or _public(record)
    if language == source.get("language"):
        return source
    cached = (record.get("translations") or {}).get(language)
    if cached:
        return cached
    return translate_stored_analysis(source, language)


def _server_error(exc: Exception, message: str) -> HTTPException:
    # Provider errors can contain request URLs or keys: log them, show a generic message.
    logger.exception("%s", message)
    return HTTPException(status_code=500, detail=message)

ALLOWED_MIME_TYPES = {
    "application/pdf",
    "image/jpeg",
    "image/jpg",
    "image/png",
}

@router.post("/api/documents/analyze")
def analyze_document(
    file: UploadFile = File(...),
    selected_state: str = Form(...),
    language: str = Form("English"),
    confirm_detected_state: str = Form("false"),
    current_user: Dict[str, str] = Depends(get_current_user),
):
    if selected_state not in SUPPORTED_STATES:
        raise HTTPException(
            status_code=400,
            detail="Please select the state relevant to your document before uploading and analysing.",
        )
    if language not in SUPPORTED_LANGUAGES:
        raise HTTPException(status_code=400, detail="Unsupported language selected.")

    mime_type = (file.content_type or "").lower().strip()
    if mime_type not in ALLOWED_MIME_TYPES:
        raise HTTPException(
            status_code=400,
            detail="Invalid file type. Only PDF, JPG, JPEG, and PNG files are accepted.",
        )

    settings = get_settings()
    # Read at most limit + 1 bytes so an oversized upload is never held in memory whole.
    file_bytes = file.file.read(settings.max_upload_bytes + 1)
    file.file.close()

    if not file_bytes:
        raise HTTPException(
            status_code=400,
            detail="Please upload a PDF, JPG, JPEG, or PNG document.",
        )
    if len(file_bytes) > settings.max_upload_bytes:
        del file_bytes
        raise HTTPException(
            status_code=400,
            detail=f"File exceeds {settings.max_upload_mb} MB limit. Please upload a smaller file.",
        )

    try:
        # Stage 1 & 2: Strictly in-memory OCR/PDF extraction; never persist file or raw text
        ocr = extract_and_validate_document(file_bytes, mime_type)
    finally:
        # Release uploaded file buffer immediately
        del file_bytes

    try:
        analysis = analyze_document_pipeline(
            ocr=ocr,
            selected_state=selected_state,
            language=language,
            confirm_detected_state=(confirm_detected_state.lower() == "true"),
        )
    except LlmConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise _server_error(exc, "Document analysis failed. Please try again.") from exc

    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    analysis_id: Optional[str] = None
    auto_created_reminders: List[Dict[str, Any]] = []

    # Only saved analyses get an id; the frontend hides Q&A and translation without one.
    if (
        not analysis["state_mismatch"]
        and analysis["ocr_quality"] not in ("empty", "unreadable")
    ):
        analysis_id = str(uuid.uuid4())
        record = {
            **analysis,
            "analysis_id": analysis_id,
            "user_id": current_user["id"],
            "document_label": analysis.get("document_label")
            or analysis.get("document_type")
            or "Document Analysis",
            "created_at": now,
        }
        # Privacy guarantee: only structured analysis & metadata saved; zero raw file or raw OCR text
        db.analyses.insert(record)

    return {
        "analysis": {
            **analysis,
            "analysis_id": analysis_id,
            "analyzed_at": now,
            "auto_created_reminders": auto_created_reminders,
        }
    }


@router.get("/api/analyses")
def list_analyses(current_user: Dict[str, str] = Depends(get_current_user)):
    items = db.analyses.list_by_user(current_user["id"])
    return {"analyses": [_public(item) for item in items]}


@router.get("/api/analyses/{analysis_id}")
def get_analysis(
    analysis_id: str,
    language: Optional[str] = Query(default=None),
    current_user: Dict[str, str] = Depends(get_current_user),
):
    record = db.analyses.find_by_id_for_user(analysis_id, current_user["id"])
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found.")

    if language and language in SUPPORTED_LANGUAGES:
        # Read-only: GET never changes the stored record.
        try:
            return {"analysis": _public(_translated_view(record, language))}
        except LlmConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except Exception as exc:
            raise _server_error(exc, "Translation failed. Please try again.") from exc

    return {"analysis": _public(record)}


@router.post("/api/analyses/{analysis_id}/translate")
def translate_analysis(
    analysis_id: str,
    payload: TranslateAnalysisRequest,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    if payload.language not in SUPPORTED_LANGUAGES:
        raise HTTPException(status_code=400, detail="Valid target language is required.")

    record = db.analyses.find_by_id_for_user(analysis_id, current_user["id"])
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found.")

    try:
        view = _public(_translated_view(record, payload.language))
    except LlmConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise _server_error(exc, "Translation failed. Please try again.") from exc

    # The visible fields follow the chosen language; the original and every
    # translation are kept so later switches start from the original text.
    source = record.get("source") or _public(record)
    translations = {**(record.get("translations") or {}), payload.language: view}
    saved = db.analyses.update_for_user(
        analysis_id,
        current_user["id"],
        {**view, "source": source, "translations": translations},
    )
    return {"analysis": _public(saved) if saved else view}


@router.post("/api/analyses/{analysis_id}/ask")
def ask_question(
    analysis_id: str,
    payload: AskQuestionRequest,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    if not payload.question or len(payload.question.strip()) < 2:
        raise HTTPException(
            status_code=400, detail="Please provide a question about your document."
        )

    record = db.analyses.find_by_id_for_user(analysis_id, current_user["id"])
    if not record:
        raise HTTPException(status_code=404, detail="Analysis record not found.")

    target_lang = (
        payload.language
        if payload.language in SUPPORTED_LANGUAGES
        else record.get("language", "English")
    )
    try:
        answer = answer_document_question(
            analysis=_public(record),
            question=payload.question.strip(),
            language=target_lang,
        )
        return {"answer": answer}
    except LlmConfigurationError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except Exception as exc:
        raise _server_error(exc, "Could not answer the question. Please try again.") from exc


@router.delete("/api/analyses/{analysis_id}")
def delete_analysis(
    analysis_id: str,
    current_user: Dict[str, str] = Depends(get_current_user),
):
    deleted = db.analyses.delete_for_user(analysis_id, current_user["id"])
    if not deleted:
        raise HTTPException(status_code=404, detail="Analysis record not found.")
    return {"message": "Analysis removed from History."}
