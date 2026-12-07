from __future__ import annotations

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, Field


class ImportantDetailItem(BaseModel):
    label: str
    value: str
    source_type: Literal["Document Fact", "AI Explanation"] = "Document Fact"


class ImportantDateItem(BaseModel):
    label: str = "Date"
    date_text: str = ""
    iso_date: Optional[str] = ""
    date_type: str = "uncertain_date"
    is_inferred: bool = False
    original_date_text: str = ""
    normalized_date: Optional[str] = None
    surrounding_context: str = ""
    associated_action: str = ""
    associated_action_localized: str = ""
    is_actionable_deadline: bool = False
    confidence: str = "low"
    explanation: str = ""


class MatchedOfficialSource(BaseModel):
    id: str
    department_name: str
    website_name: str
    official_domain: str
    verified_url: str
    source_type: Literal["State Government", "Central Government"]
    why_relevant: str
    what_to_verify: str
    last_verified_date: str
    match_score: int


class MatchedGovernmentScheme(BaseModel):
    id: str
    scheme_name: str
    applicability: str
    responsible_department: str
    eligibility_conditions: str
    required_documents: List[str]
    application_procedure: str
    benefits: str
    important_dates: str
    official_application_url: str
    official_source: str
    last_verified_date: str


class TranslateAnalysisRequest(BaseModel):
    language: str


class AskQuestionRequest(BaseModel):
    question: str
    language: Optional[str] = None


class SpeakRequest(BaseModel):
    text: str
    language: Optional[str] = "English"


class AnalysisPayload(BaseModel):
    analysis_id: Optional[str] = None
    document_label: Optional[str] = ""
    classification: str
    is_government_document: bool
    is_project_relevant: bool
    has_actionable_deadline: bool = False
    document_type: str
    document_category: str
    issuing_authority: str
    issuing_department: str
    selected_state: str
    detected_state: str
    state_mismatch: bool
    state_mismatch_message: str
    ocr_quality: str
    ocr_confidence_note: str
    confidence: str
    language: str
    short_classification_message: str
    summary: str
    purpose: str
    why_received: str
    important_details: List[ImportantDetailItem] = Field(default_factory=list)
    important_dates: List[ImportantDateItem] = Field(default_factory=list)
    what_it_means: str
    validity_information: str
    required_actions: List[str] = Field(default_factory=list)
    checklist: List[str] = Field(default_factory=list)
    required_documents: List[str] = Field(default_factory=list)
    verification_guidance: List[str] = Field(default_factory=list)
    official_source_matches: List[MatchedOfficialSource] = Field(default_factory=list)
    official_source_note: str
    related_schemes: List[MatchedGovernmentScheme] = Field(default_factory=list)
    uncertainties: List[str] = Field(default_factory=list)
    disclaimer: str
    analyzed_at: Optional[str] = None
    created_at: Optional[str] = None
    auto_created_reminders: Optional[List[Dict[str, Any]]] = None
