from __future__ import annotations

from typing import Literal, Tuple

SUPPORTED_STATES: Tuple[str, ...] = (
    "Karnataka",
    "Andhra Pradesh",
    "Tamil Nadu",
    "Kerala",
    "Central Government / Not Sure",
)

SUPPORTED_LANGUAGES: Tuple[str, ...] = (
    "English",
    "Kannada",
    "Malayalam",
    "Telugu",
    "Tamil",
)

DOCUMENT_CLASSIFICATIONS: Tuple[str, ...] = (
    "Government Document",
    "Supported Official Non-Government Document",
    "Educational / Study Material",
    "Unrelated Document",
    "Uncertain / Unreadable",
)

DATE_TYPES: Tuple[str, ...] = (
    "application_deadline",
    "payment_deadline",
    "submission_deadline",
    "response_deadline",
    "appeal_deadline",
    "compliance_deadline",
    "renewal_deadline",
    "exam_registration_deadline",
    "event_date",
    "examination_date",
    "appointment_date",
    "issue_date",
    "birth_date",
    "document_creation_date",
    "print_date",
    "publication_date",
    "transaction_date",
    "historical_date",
    "example_reference_date",
    "address_or_id_date",
    "expiry_date",
    "hearing_date",
    "other",
    "uncertain_date",
)

ACTIONABLE_DEADLINE_TYPES: Tuple[str, ...] = (
    "application_deadline",
    "payment_deadline",
    "submission_deadline",
    "response_deadline",
    "appeal_deadline",
    "compliance_deadline",
    "renewal_deadline",
    "exam_registration_deadline",
)

REMINDER_OFFSETS: Tuple[str, ...] = (
    "same_day",
    "one_day_before",
    "three_days_before",
    "seven_days_before",
    "custom",
)

DEFAULT_NOTIFICATION_PREFERENCES = {
    "in_app": False,
    "email": True,
    "browser_push": False,
}

SupportedState = Literal[
    "Karnataka",
    "Andhra Pradesh",
    "Tamil Nadu",
    "Kerala",
    "Central Government / Not Sure",
]

SupportedLanguage = Literal[
    "English",
    "Kannada",
    "Malayalam",
    "Telugu",
    "Tamil",
]

DocumentClassification = Literal[
    "Government Document",
    "Supported Official Non-Government Document",
    "Educational / Study Material",
    "Unrelated Document",
    "Uncertain / Unreadable",
]

OffsetType = Literal[
    "same_day",
    "one_day_before",
    "three_days_before",
    "seven_days_before",
    "custom",
]
