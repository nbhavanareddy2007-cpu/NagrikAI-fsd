from __future__ import annotations

from fastapi import APIRouter, Query

from app.database import db
from app.models.domain import SUPPORTED_STATES
from app.services.government_source_service import (
    detect_authority_scope_from_text,
    match_official_sources,
)

router = APIRouter(tags=["Official Sources & Schemes"])


@router.get("/api/official-sources")
async def list_official_sources(
    state: str = Query(default=""),
    q: str = Query(default=""),
):
    sources = db.official_sources.list_all()
    if state and state != "All":
        state_lower = state.lower()
        sources = [
            s
            for s in sources
            if str(s.get("state", "")).lower() == state_lower
            or str(s.get("source_type", "")).lower() == state_lower
        ]

    query_lower = q.lower().strip()
    if query_lower:
        sources = [
            s
            for s in sources
            if query_lower in str(s.get("department_name", "")).lower()
            or query_lower in str(s.get("website_name", "")).lower()
            or query_lower in str(s.get("official_domain", "")).lower()
            or any(query_lower in str(k).lower() for k in (s.get("keywords") or []))
        ]
    return {"sources": sources}


@router.get("/api/official-sources/match")
async def match_sources(
    text: str = Query(default=""),
    state: str = Query(default="Central Government / Not Sure"),
    is_central: bool = Query(default=False),
    document_type: str = Query(default=""),
    document_category: str = Query(default=""),
    issuing_authority: str = Query(default=""),
    issuing_department: str = Query(default=""),
):
    scope = detect_authority_scope_from_text(text, "")
    central_flag = is_central or bool(scope["isCentral"])
    valid_state = state if state in SUPPORTED_STATES else "Central Government / Not Sure"
    return match_official_sources(
        extracted_text=text,
        selected_state=valid_state,
        detected_state="Central Government" if central_flag else scope["detectedState"],
        is_central=central_flag,
        document_type=document_type,
        document_category=document_category,
        issuing_authority=issuing_authority,
        issuing_department=issuing_department,
    )


@router.get("/api/government-schemes")
async def list_government_schemes(state: str = Query(default="")):
    schemes = db.government_schemes.list_all()
    if state and state != "All":
        state_lower = state.lower()
        schemes = [
            s
            for s in schemes
            if str(s.get("applicability", "")).lower() == state_lower
        ]
    return {"schemes": schemes}
