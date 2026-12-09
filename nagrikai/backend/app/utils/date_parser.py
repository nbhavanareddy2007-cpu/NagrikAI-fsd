from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Optional
from zoneinfo import ZoneInfo

from app.models.domain import ACTIONABLE_DEADLINE_TYPES, REMINDER_OFFSETS

IST_ZONE = ZoneInfo("Asia/Kolkata")

_DEADLINE_CUE_RE = re.compile(
    r"\b(?:"
    r"last date|deadline|due date|due on|due by|payment due|payable by|"
    r"pay by|submit by|submitted by|submission by|reply by|respond by|"
    r"objection by|appeal by|file by|renew by|comply by|no later than|"
    r"on or before|must be (?:submitted|paid|filed|renewed|completed) by"
    r")\b|"
    r"ಕೊನೆಯ ದಿನಾಂಕ|ಅಂತಿಮ ದಿನಾಂಕ|ಪಾವತಿಸಬೇಕು|ಸಲ್ಲಿಸಬೇಕು|"
    r"അവസാന തീയതി|അവസാന തിയതി|അടയ്ക്കണം|സമർപ്പിക്കണം|"
    r"చివరి తేదీ|గడువు తేదీ|చెల్లించాలి|సమర్పించాలి|"
    r"கடைசி தேதி|காலக்கெடு|செலுத்த வேண்டும்|சமர்ப்பிக்க வேண்டும்",
    re.IGNORECASE,
)


def get_today_ist_date_string() -> str:
    return datetime.now(IST_ZONE).strftime("%Y-%m-%d")


def parse_document_date(value: Any) -> Optional[str]:
    raw = str(value or "").strip()
    if not raw:
        return None

    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        try:
            return date.fromisoformat(raw).isoformat()
        except ValueError:
            return None

    numeric = re.fullmatch(r"(\d{1,2})[./-](\d{1,2})[./-](\d{4})", raw)
    if numeric:
        first, second, year = (int(part) for part in numeric.groups())
        if first > 12 and second <= 12:
            day, month = first, second
        elif second > 12 and first <= 12:
            month, day = first, second
        elif first == second and first <= 12:
            day = month = first
        else:
            return None
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None

    ordinal_free = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", raw, flags=re.IGNORECASE)
    for fmt in ("%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y"):
        try:
            return datetime.strptime(ordinal_free, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def normalize_quote(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"\s+", " ", normalized).strip()


def is_validated_actionable_deadline(
    date_item: Dict[str, Any], document_text: Optional[str] = None
) -> bool:
    date_type = str(date_item.get("date_type") or "")
    if (
        date_item.get("is_actionable_deadline") is not True
        or date_type not in ACTIONABLE_DEADLINE_TYPES
        or date_item.get("is_inferred") is True
        or date_item.get("confidence") not in ("high", "medium")
    ):
        return False

    original_date = str(
        date_item.get("original_date_text") or date_item.get("date_text") or ""
    ).strip()
    surrounding_context = str(date_item.get("surrounding_context") or "").strip()
    associated_action = str(date_item.get("associated_action") or "").strip()
    normalized_date = parse_document_date(original_date)
    if (
        not normalized_date
        or date_item.get("normalized_date") != normalized_date
        or not surrounding_context
        or not associated_action
    ):
        return False

    context_normalized = normalize_quote(surrounding_context)
    if (
        normalize_quote(original_date) not in context_normalized
        or normalize_quote(associated_action) not in context_normalized
        or not _DEADLINE_CUE_RE.search(surrounding_context)
    ):
        return False

    if document_text is not None and normalize_quote(surrounding_context) not in normalize_quote(
        document_text
    ):
        return False
    return True


def resolve_deadline_iso_date(date_item: Dict[str, Any]) -> Optional[str]:
    raw = date_item.get("original_date_text") or date_item.get("date_text")
    parsed = parse_document_date(raw)
    if not parsed:
        return None

    normalized = date_item.get("normalized_date")
    if normalized is not None and normalized != parsed:
        return None
    return parsed


def compute_remind_at_iso(
    deadline_date: str,
    offset_type: str = "one_day_before",
    custom_datetime: Optional[str] = None,
) -> str:
    if parse_document_date(deadline_date) != deadline_date:
        raise ValueError("Enter a valid reminder date.")
    if offset_type not in REMINDER_OFFSETS:
        raise ValueError("Select a valid reminder timing.")

    if offset_type == "custom":
        if not custom_datetime or not custom_datetime.strip():
            raise ValueError("A custom reminder date and time is required.")
        raw = custom_datetime.strip()
        try:
            if raw.endswith("Z"):
                parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            else:
                parsed = datetime.fromisoformat(raw)
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=IST_ZONE)
            return parsed.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
        except ValueError as exc:
            raise ValueError("Enter a valid custom reminder date and time.") from exc

    date_obj = date.fromisoformat(deadline_date)

    ist_morning = datetime(
        date_obj.year, date_obj.month, date_obj.day, 9, 0, 0, tzinfo=IST_ZONE
    )
    offset_days_map = {
        "same_day": 0,
        "one_day_before": 1,
        "three_days_before": 3,
        "seven_days_before": 7,
    }
    days = offset_days_map[offset_type]
    target = ist_morning - timedelta(days=days)
    return target.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
