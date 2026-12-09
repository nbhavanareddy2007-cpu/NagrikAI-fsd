from __future__ import annotations

import html
import json
import logging
from typing import Any, Dict, List

import httpx

from app.config import get_settings
from app.models.domain import SUPPORTED_LANGUAGES
from app.services.llm_provider import AiServiceUnavailable, get_llm_provider, parse_json_object
from app.utils.language_check import language_problems

logger = logging.getLogger("nagrikai.translation")

GOOGLE_LANG_CODES: Dict[str, str] = {
    "English": "en",
    "Kannada": "kn",
    "Malayalam": "ml",
    "Telugu": "te",
    "Tamil": "ta",
}


def _build_translation_payload(record: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "document_label": record.get("document_label", ""),
        "document_type": record.get("document_type", ""),
        "document_category": record.get("document_category", ""),
        "issuing_authority": record.get("issuing_authority", ""),
        "issuing_department": record.get("issuing_department", ""),
        "detected_state": record.get("detected_state", ""),
        "ocr_confidence_note": record.get("ocr_confidence_note", ""),
        "short_classification_message": record.get("short_classification_message", ""),
        "summary": record.get("summary", ""),
        "purpose": record.get("purpose", ""),
        "why_received": record.get("why_received", ""),
        "important_details": record.get("important_details") or [],
        "important_dates_labels": [
            d.get("label", "") for d in (record.get("important_dates") or [])
        ],
        "important_dates_text": [
            {
                "associated_action": d.get("associated_action", ""),
                "explanation": d.get("explanation", ""),
            }
            for d in (record.get("important_dates") or [])
        ],
        "what_it_means": record.get("what_it_means", ""),
        "validity_information": record.get("validity_information", ""),
        "required_actions": record.get("required_actions") or [],
        "checklist": record.get("checklist") or [],
        "required_documents": record.get("required_documents") or [],
        "verification_guidance": record.get("verification_guidance") or [],
        "official_sources_text": [
            {
                "department_name": m.get("department_name", ""),
                "website_name": m.get("website_name", ""),
                "why_relevant": m.get("why_relevant", ""),
                "what_to_verify": m.get("what_to_verify", ""),
            }
            for m in (record.get("official_source_matches") or [])
        ],
        "official_source_note": record.get("official_source_note", ""),
        "related_schemes_text": [
            {
                "scheme_name": s.get("scheme_name", ""),
                "responsible_department": s.get("responsible_department", ""),
                "eligibility_conditions": s.get("eligibility_conditions", ""),
                "benefits": s.get("benefits", ""),
                "application_procedure": s.get("application_procedure", ""),
            }
            for s in (record.get("related_schemes") or [])
        ],
        "uncertainties": record.get("uncertainties") or [],
        "disclaimer": record.get("disclaimer", ""),
    }


def _apply_translated_payload(
    record: Dict[str, Any], target_language: str, translated: Dict[str, Any]
) -> Dict[str, Any]:
    dates_labels = translated.get("important_dates_labels") or []
    dates_text = translated.get("important_dates_text") or []
    updated_dates = []
    for idx, d in enumerate(record.get("important_dates") or []):
        new_d = dict(d)
        if idx < len(dates_labels) and dates_labels[idx]:
            new_d["label"] = dates_labels[idx]
        if idx < len(dates_text) and isinstance(dates_text[idx], dict):
            translated_date = dates_text[idx]
            new_d["associated_action_localized"] = translated_date.get(
                "associated_action"
            ) or new_d.get("associated_action_localized") or new_d.get(
                "associated_action", ""
            )
            new_d["explanation"] = translated_date.get("explanation") or new_d.get(
                "explanation", ""
            )
        updated_dates.append(new_d)

    sources_text = translated.get("official_sources_text") or []
    updated_sources = []
    for idx, m in enumerate(record.get("official_source_matches") or []):
        new_m = dict(m)
        if idx < len(sources_text) and isinstance(sources_text[idx], dict):
            t_src = sources_text[idx]
            new_m["department_name"] = t_src.get("department_name") or m.get("department_name")
            new_m["website_name"] = t_src.get("website_name") or m.get("website_name")
            new_m["why_relevant"] = t_src.get("why_relevant") or m.get("why_relevant")
            new_m["what_to_verify"] = t_src.get("what_to_verify") or m.get("what_to_verify")
        updated_sources.append(new_m)

    schemes_text = translated.get("related_schemes_text") or []
    updated_schemes = []
    for idx, s in enumerate(record.get("related_schemes") or []):
        new_s = dict(s)
        if idx < len(schemes_text) and isinstance(schemes_text[idx], dict):
            t_sch = schemes_text[idx]
            new_s["scheme_name"] = t_sch.get("scheme_name") or s.get("scheme_name")
            new_s["responsible_department"] = t_sch.get("responsible_department") or s.get(
                "responsible_department"
            )
            new_s["eligibility_conditions"] = t_sch.get("eligibility_conditions") or s.get(
                "eligibility_conditions"
            )
            new_s["benefits"] = t_sch.get("benefits") or s.get("benefits")
            new_s["application_procedure"] = t_sch.get("application_procedure") or s.get(
                "application_procedure"
            )
        updated_schemes.append(new_s)

    raw_details = translated.get("important_details")
    if isinstance(raw_details, list):
        updated_details = [
            {
                "label": str(d.get("label") or "Detail"),
                "value": str(d.get("value") or ""),
                "source_type": (
                    "AI Explanation"
                    if d.get("source_type") == "AI Explanation"
                    else "Document Fact"
                ),
            }
            for d in raw_details
            if isinstance(d, dict)
        ]
    else:
        updated_details = record.get("important_details") or []

    updated = dict(record)
    updated["language"] = target_language
    for key in (
        "document_label",
        "document_type",
        "document_category",
        "issuing_authority",
        "issuing_department",
        "detected_state",
        "ocr_confidence_note",
        "short_classification_message",
        "summary",
        "purpose",
        "why_received",
        "what_it_means",
        "validity_information",
        "official_source_note",
        "disclaimer",
    ):
        val = translated.get(key)
        if val is not None and val != "":
            updated[key] = val

    for list_key in (
        "required_actions",
        "checklist",
        "required_documents",
        "verification_guidance",
        "uncertainties",
    ):
        val = translated.get(list_key)
        if isinstance(val, list):
            updated[list_key] = val

    updated["important_details"] = updated_details
    updated["important_dates"] = updated_dates
    updated["official_source_matches"] = updated_sources
    updated["related_schemes"] = updated_schemes
    return updated


def _google_translate_batch(texts: List[str], target_code: str, api_key: str) -> List[str]:
    if not texts:
        return []
    # Key goes in a header, not the URL, so it never appears in error messages or logs.
    url = "https://translation.googleapis.com/language/translate/v2"
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            url,
            headers={"x-goog-api-key": api_key},
            json={"q": texts, "target": target_code, "format": "text"},
        )
        resp.raise_for_status()
        data = resp.json()
    translations = data.get("data", {}).get("translations", [])
    return [html.unescape(item.get("translatedText", "")) for item in translations]


def _translate_via_google_api(
    record: Dict[str, Any], target_language: str, api_key: str
) -> Dict[str, Any]:
    target_code = GOOGLE_LANG_CODES.get(target_language, "en")
    payload = _build_translation_payload(record)

    flat_strings: List[str] = []
    # Collect strings cleanly in deterministic order
    scalar_keys = [
        "document_label",
        "document_type",
        "document_category",
        "issuing_authority",
        "issuing_department",
        "detected_state",
        "ocr_confidence_note",
        "short_classification_message",
        "summary",
        "purpose",
        "why_received",
        "what_it_means",
        "validity_information",
        "official_source_note",
        "disclaimer",
    ]
    for k in scalar_keys:
        flat_strings.append(str(payload.get(k) or ""))

    details = payload["important_details"]
    for d in details:
        flat_strings.append(str(d.get("label") or ""))
        flat_strings.append(str(d.get("value") or ""))

    date_labels = payload["important_dates_labels"]
    for lbl in date_labels:
        flat_strings.append(str(lbl or ""))

    dates_text = payload["important_dates_text"]
    for date_text in dates_text:
        flat_strings.append(str(date_text.get("associated_action") or ""))
        flat_strings.append(str(date_text.get("explanation") or ""))

    list_keys = [
        "required_actions",
        "checklist",
        "required_documents",
        "verification_guidance",
        "uncertainties",
    ]
    for lk in list_keys:
        for item in payload[lk]:
            flat_strings.append(str(item or ""))

    sources_text = payload["official_sources_text"]
    for st in sources_text:
        for sk in ("department_name", "website_name", "why_relevant", "what_to_verify"):
            flat_strings.append(str(st.get(sk) or ""))

    schemes_text = payload["related_schemes_text"]
    for sc in schemes_text:
        for sck in (
            "scheme_name",
            "responsible_department",
            "eligibility_conditions",
            "benefits",
            "application_procedure",
        ):
            flat_strings.append(str(sc.get(sck) or ""))

    non_empty_indices = [i for i, s in enumerate(flat_strings) if s.strip()]
    non_empty_vals = [flat_strings[i] for i in non_empty_indices]
    translated_vals: List[str] = []
    for start in range(0, len(non_empty_vals), 50):
        chunk = non_empty_vals[start : start + 50]
        translated_vals.extend(_google_translate_batch(chunk, target_code, api_key))

    rebuilt = list(flat_strings)
    for pos, idx in enumerate(non_empty_indices):
        if pos < len(translated_vals):
            rebuilt[idx] = translated_vals[pos]

    cursor = 0
    translated_payload: Dict[str, Any] = {}
    for k in scalar_keys:
        translated_payload[k] = rebuilt[cursor]
        cursor += 1

    new_details = []
    for d in details:
        new_details.append(
            {
                "label": rebuilt[cursor],
                "value": rebuilt[cursor + 1],
                "source_type": d.get("source_type", "Document Fact"),
            }
        )
        cursor += 2
    translated_payload["important_details"] = new_details

    new_date_labels = rebuilt[cursor : cursor + len(date_labels)]
    cursor += len(date_labels)
    translated_payload["important_dates_labels"] = new_date_labels

    new_dates_text = []
    for _ in dates_text:
        new_dates_text.append(
            {
                "associated_action": rebuilt[cursor],
                "explanation": rebuilt[cursor + 1],
            }
        )
        cursor += 2
    translated_payload["important_dates_text"] = new_dates_text

    for lk in list_keys:
        count = len(payload[lk])
        translated_payload[lk] = rebuilt[cursor : cursor + count]
        cursor += count

    new_sources = []
    for _ in sources_text:
        new_sources.append(
            {
                "department_name": rebuilt[cursor],
                "website_name": rebuilt[cursor + 1],
                "why_relevant": rebuilt[cursor + 2],
                "what_to_verify": rebuilt[cursor + 3],
            }
        )
        cursor += 4
    translated_payload["official_sources_text"] = new_sources

    new_schemes = []
    for _ in schemes_text:
        new_schemes.append(
            {
                "scheme_name": rebuilt[cursor],
                "responsible_department": rebuilt[cursor + 1],
                "eligibility_conditions": rebuilt[cursor + 2],
                "benefits": rebuilt[cursor + 3],
                "application_procedure": rebuilt[cursor + 4],
            }
        )
        cursor += 5
    translated_payload["related_schemes_text"] = new_schemes

    return _apply_translated_payload(record, target_language, translated_payload)


def translate_stored_analysis(
    record: Dict[str, Any], target_language: str
) -> Dict[str, Any]:
    if target_language not in SUPPORTED_LANGUAGES:
        raise ValueError("Unsupported language requested.")
    if record.get("language") == target_language:
        return record

    settings = get_settings()
    provider_choice = (settings.translation_provider or "llm").strip().lower()
    if provider_choice == "google_translate":
        api_key = settings.google_translate_api_key.strip()
        if not api_key:
            raise RuntimeError(
                "GOOGLE_TRANSLATE_API_KEY is not configured in .env for TRANSLATION_PROVIDER=google_translate."
            )
        return _verified(
            _translate_via_google_api(record, target_language, api_key), target_language
        )

    llm = get_llm_provider()
    payload = _build_translation_payload(record)
    schema = {
        "type": "OBJECT",
        "properties": {
            "document_label": {"type": "STRING"},
            "document_type": {"type": "STRING"},
            "document_category": {"type": "STRING"},
            "issuing_authority": {"type": "STRING"},
            "issuing_department": {"type": "STRING"},
            "detected_state": {"type": "STRING"},
            "ocr_confidence_note": {"type": "STRING"},
            "short_classification_message": {"type": "STRING"},
            "summary": {"type": "STRING"},
            "purpose": {"type": "STRING"},
            "why_received": {"type": "STRING"},
            "important_details": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "label": {"type": "STRING"},
                        "value": {"type": "STRING"},
                        "source_type": {"type": "STRING"},
                    },
                    "required": ["label", "value", "source_type"],
                },
            },
            "important_dates_labels": {"type": "ARRAY", "items": {"type": "STRING"}},
            "important_dates_text": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "associated_action": {"type": "STRING"},
                        "explanation": {"type": "STRING"},
                    },
                    "required": ["associated_action", "explanation"],
                },
            },
            "what_it_means": {"type": "STRING"},
            "validity_information": {"type": "STRING"},
            "required_actions": {"type": "ARRAY", "items": {"type": "STRING"}},
            "checklist": {"type": "ARRAY", "items": {"type": "STRING"}},
            "required_documents": {"type": "ARRAY", "items": {"type": "STRING"}},
            "verification_guidance": {"type": "ARRAY", "items": {"type": "STRING"}},
            "official_sources_text": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "department_name": {"type": "STRING"},
                        "website_name": {"type": "STRING"},
                        "why_relevant": {"type": "STRING"},
                        "what_to_verify": {"type": "STRING"},
                    },
                    "required": [
                        "department_name",
                        "website_name",
                        "why_relevant",
                        "what_to_verify",
                    ],
                },
            },
            "official_source_note": {"type": "STRING"},
            "related_schemes_text": {
                "type": "ARRAY",
                "items": {
                    "type": "OBJECT",
                    "properties": {
                        "scheme_name": {"type": "STRING"},
                        "responsible_department": {"type": "STRING"},
                        "eligibility_conditions": {"type": "STRING"},
                        "benefits": {"type": "STRING"},
                        "application_procedure": {"type": "STRING"},
                    },
                    "required": [
                        "scheme_name",
                        "responsible_department",
                        "eligibility_conditions",
                        "benefits",
                        "application_procedure",
                    ],
                },
            },
            "uncertainties": {"type": "ARRAY", "items": {"type": "STRING"}},
            "disclaimer": {"type": "STRING"},
        },
        "required": [
            "document_label",
            "document_type",
            "document_category",
            "issuing_authority",
            "issuing_department",
            "detected_state",
            "ocr_confidence_note",
            "short_classification_message",
            "summary",
            "purpose",
            "why_received",
            "important_details",
            "important_dates_labels",
            "important_dates_text",
            "what_it_means",
            "validity_information",
            "required_actions",
            "checklist",
            "required_documents",
            "verification_guidance",
            "official_sources_text",
            "official_source_note",
            "related_schemes_text",
            "uncertainties",
            "disclaimer",
        ],
    }

    prompt = (
        f"Translate the following NagrikAI JSON analysis cleanly and completely into {target_language}. "
        "Preserve all masked IDs (like XXXX-XXXX-1234), numbers, currency amounts, dates, date types, original date text, source context, deadline flags, and URLs accurately. "
        'Keep each important_details[i].source_type strictly as "Document Fact" or "AI Explanation" (never translate enum string). '
        f"Translate EVERY other prose field, including important_dates_text actions and explanations, naturally into {target_language}. "
        "Do not translate verbatim date context or original date text.\n\n"
        + json.dumps(payload, ensure_ascii=False)
    )
    system_instruction = (
        "You are an accurate Indian multilingual translator for NagrikAI. Output strict JSON only. "
        "Keep URLs, amounts, dates and reference numbers exactly as written."
    )
    result = None
    for attempt in range(2):
        raw = llm.generate_text(
            system_instruction=system_instruction,
            user_prompt=prompt,
            response_json_schema=schema,
        )
        result = _apply_translated_payload(record, target_language, parse_json_object(raw))
        problems = language_problems(result, target_language)
        if not problems:
            return result
        logger.warning(
            "Translation to %s came back in another language (%s); attempt %d.",
            target_language, ", ".join(problems), attempt + 1,
        )
        system_instruction += (
            f" Your previous answer was not in {target_language}: write every prose field "
            f"entirely in {target_language} script."
        )
    return _verified(result, target_language)


def _verified(result: Dict[str, Any], target_language: str) -> Dict[str, Any]:
    """The translation, unless it is not actually in the target language: then a clear
    error, never English (or another language) shown under the chosen label."""
    problems = language_problems(result, target_language)
    if problems:
        raise AiServiceUnavailable(
            f"The translation into {target_language} failed (fields: {', '.join(problems)}).",
            code="ai_language_failed",
        )
    return result
