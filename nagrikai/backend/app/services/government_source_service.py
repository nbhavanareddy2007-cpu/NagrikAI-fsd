from __future__ import annotations

import re
from functools import lru_cache
from typing import Any, Dict, List, Set

from app.database import db

STATE_SIGNALS: Dict[str, List[str]] = {
    "Karnataka": [
        "karnataka",
        "bescom",
        "mescom",
        "hescom",
        "gescom",
        "nadakacheri",
        "seva sindhu",
        "sevasindhu",
        "bhoomi",
        "kaveri",
        "bbmp",
        "bengaluru",
        "bangalore",
        "mysuru",
        "mangaluru",
        "sakala",
        "ajsk",
        "rd00",
    ],
    "Andhra Pradesh": [
        "andhra pradesh",
        "meeseva",
        "mee seva",
        "meebhoomi",
        "apspdcl",
        "apepdcl",
        "apcpdcl",
        "grama sachivalayam",
        "ward sachivalayam",
        "amaravati",
        "vijayawada",
        "visakhapatnam",
        "tirupati",
        "adangal",
        "ccla",
    ],
    "Tamil Nadu": [
        "tamil nadu",
        "tamilnadu",
        "tangedco",
        "tneb",
        "tnesevai",
        "e-sevai",
        "tnega",
        "tnreginet",
        "patta",
        "chitta",
        "chennai",
        "madurai",
        "coimbatore",
        "salem",
        "tiruchirappalli",
    ],
    "Kerala": [
        "kerala",
        "kseb",
        "ksebl",
        "akshaya",
        "e-district kerala",
        "edistrict.kerala",
        "erekha",
        "e-rekha",
        "thiruvananthapuram",
        "kochi",
        "ernakulam",
        "kozhikode",
        "thandapper",
    ],
}

CENTRAL_SIGNALS: List[str] = [
    "income tax department",
    "incometax.gov.in",
    "central board of direct taxes",
    "cbdt",
    "cpc bengaluru",
    "section 143(1)",
    "section 139(9)",
    "section 148",
    "assessment year",
    "document identification number",
    "gstin",
    "cgst",
    "cbic",
    "uidai",
    "aadhaar",
    "epfo",
    "employees provident fund",
    "uan",
    "passport seva",
    "regional passport office",
    "ministry of external affairs",
    "digilocker",
    "parivahan",
    "ministry of road transport",
    "government of india",
]


def get_verified_url_allowlist() -> Set[str]:
    """Builds strict allowlist of verified URLs from persisted datasets."""
    allowed: Set[str] = set()
    for src in db.official_sources.list_all():
        url = str(src.get("verified_url") or "").strip()
        if url:
            allowed.add(url)
    for sch in db.government_schemes.list_all():
        url = str(sch.get("official_application_url") or "").strip()
        if url:
            allowed.add(url)
    return allowed


def validate_official_url(url: str) -> bool:
    return url.strip() in get_verified_url_allowlist()


@lru_cache(maxsize=None)
def _signal_pattern(signal: str) -> re.Pattern[str]:
    # Whole-word match, so "uan" doesn't fire inside "loan" or "issuance".
    # Digits may follow, for reference-number prefixes such as "rd00123".
    return re.compile(r"(?<![a-z0-9])" + re.escape(signal) + r"(?![a-z])")


def _has_signal(signal: str, lower_text: str) -> bool:
    return bool(_signal_pattern(signal).search(lower_text))


def detect_authority_scope_from_text(text: str, ai_detected_state: str) -> Dict[str, Any]:
    lower = (text or "").lower()

    central_matches = [sig for sig in CENTRAL_SIGNALS if _has_signal(sig, lower)]
    central_hits = len(central_matches)

    # A state word inside a central signal ("bengaluru" in "cpc bengaluru") is
    # part of the central office's name, not evidence for the state.
    state_text = lower
    for sig in central_matches:
        state_text = _signal_pattern(sig).sub(" ", state_text)

    state_scores: Dict[str, int] = {
        "Karnataka": 0,
        "Andhra Pradesh": 0,
        "Tamil Nadu": 0,
        "Kerala": 0,
    }

    for state, signals in STATE_SIGNALS.items():
        for sig in signals:
            if _has_signal(sig, state_text):
                state_scores[state] += 1

    sorted_states = sorted(state_scores.items(), key=lambda x: x[1], reverse=True)
    top_state, top_score = sorted_states[0]

    if central_hits >= 2 and top_score == 0:
        return {"isCentral": True, "detectedState": "Central Government"}

    if ai_detected_state == "Central Government" and top_score == 0:
        return {"isCentral": True, "detectedState": "Central Government"}

    # Central offices sit in state cities ("Regional Passport Office, Bengaluru"):
    # when the AI says Central and the central evidence outweighs the state
    # evidence, a city name alone must not turn it into a state document.
    if (
        ai_detected_state == "Central Government"
        and central_hits >= 2
        and central_hits > top_score
    ):
        return {"isCentral": True, "detectedState": "Central Government"}

    if top_score > 0:
        tied = [state for state, score in sorted_states if score == top_score]
        if len(tied) == 1:
            return {"isCentral": False, "detectedState": top_state}
        # A tie is not evidence for either state: let the AI break it, else say Unknown.
        if ai_detected_state in tied:
            return {"isCentral": False, "detectedState": ai_detected_state}
        return {"isCentral": False, "detectedState": "Unknown"}

    if ai_detected_state in (
        "Karnataka",
        "Andhra Pradesh",
        "Tamil Nadu",
        "Kerala",
        "Central Government",
    ):
        return {
            "isCentral": ai_detected_state == "Central Government",
            "detectedState": ai_detected_state,
        }

    return {"isCentral": False, "detectedState": "Unknown"}


def match_official_sources(
    *,
    extracted_text: str,
    selected_state: str,
    detected_state: str,
    is_central: bool,
    document_type: str,
    document_category: str,
    issuing_authority: str,
    issuing_department: str,
) -> Dict[str, Any]:
    all_sources = db.official_sources.list_all()
    allowlist = {str(s.get("verified_url") or "").strip() for s in all_sources}
    text_lower = (extracted_text or "").lower()
    authority_lower = f"{issuing_authority} {issuing_department}".lower()
    doc_meta_lower = f"{document_type} {document_category}".lower()

    has_specific_selected = selected_state != "Central Government / Not Sure"
    has_specific_detected = (
        not is_central
        and detected_state in ("Karnataka", "Andhra Pradesh", "Tamil Nadu", "Kerala")
    )

    if has_specific_selected and has_specific_detected and detected_state != selected_state:
        return {
            "matches": [],
            "note": (
                f'State mismatch detected: You selected "{selected_state}", '
                f'but this document appears to be issued by an authority in "{detected_state}". '
                "Please confirm the correct state to view verified official links."
            ),
            "stateMismatch": True,
            "stateMismatchMessage": (
                f"This document appears to originate from {detected_state}, "
                f"whereas you selected {selected_state}. Confirm switching to {detected_state} "
                "to load the right department portals."
            ),
        }

    effective_state = (
        "Central Government"
        if is_central
        else (detected_state if has_specific_detected else selected_state)
    )

    scored: List[Dict[str, Any]] = []
    for src in all_sources:
        verified_url = str(src.get("verified_url") or "").strip()
        if not verified_url or verified_url not in allowlist:
            continue

        if is_central:
            if src.get("source_type") != "Central Government":
                continue
        elif effective_state != "Central Government / Not Sure":
            if (
                src.get("state") != effective_state
                and src.get("source_type") != "Central Government"
            ):
                continue

        score = 0
        reasons: List[str] = []

        domain = str(src.get("official_domain") or "").lower()
        if domain and domain in text_lower:
            score += 55
            reasons.append(f'Official domain "{src.get("official_domain")}" appears in document')

        for alias in src.get("issuing_authority_aliases") or []:
            alias_lower = str(alias).lower()
            if alias_lower in authority_lower or alias_lower in text_lower:
                score += 35
                reasons.append(f'Matched issuing authority "{alias}"')
                break

        kw_hits = 0
        for kw in src.get("keywords") or []:
            kw_lower = str(kw).lower()
            if kw_lower in text_lower or kw_lower in doc_meta_lower:
                kw_hits += 1
        if kw_hits > 0:
            score += min(40, kw_hits * 12)
            reasons.append(f"Matched {kw_hits} department-specific keyword(s)")

        for cat in src.get("related_document_categories") or []:
            cat_lower = str(cat).lower()
            if cat_lower in doc_meta_lower or (doc_meta_lower and doc_meta_lower in cat_lower):
                score += 20
                reasons.append(f'Matches document category "{cat}"')
                break

        is_generic_home = str(src.get("id") or "").endswith("-gov")
        if is_generic_home and score < 35:
            score -= 10

        if not is_central and src.get("state") == effective_state:
            score += 5

        if score >= 28:
            scored.append({"source": src, "score": score, "reasons": reasons})

    scored.sort(key=lambda item: item["score"], reverse=True)
    has_specific_match = any(
        not str(s["source"].get("id") or "").endswith("-gov") and s["score"] >= 35
        for s in scored
    )
    filtered = (
        [s for s in scored if not str(s["source"].get("id") or "").endswith("-gov")]
        if has_specific_match
        else scored
    )[:3]

    if not filtered:
        return {
            "matches": [],
            "note": (
                "We could not confidently identify the responsible government department or verify its official website. "
                "Please check the issuing authority printed on your document."
            ),
            "stateMismatch": False,
            "stateMismatchMessage": "",
        }

    matches: List[Dict[str, Any]] = []
    for item in filtered:
        source = item["source"]
        matches.append(
            {
                "id": source["id"],
                "department_name": source["department_name"],
                "website_name": source["website_name"],
                "official_domain": source["official_domain"],
                "verified_url": source["verified_url"],
                "source_type": source["source_type"],
                "why_relevant": "; ".join(item["reasons"]) or source["service_description"],
                "what_to_verify": source["verification_instructions"],
                "last_verified_date": source["last_verified_date"],
                "match_score": min(100, item["score"]),
            }
        )

    return {
        "matches": matches,
        "note": (
            "Official links are retrieved strictly from the verified NagrikAI government source registry. "
            "Clicking a link does not automatically validate the document; always verify using your reference number on the portal."
        ),
        "stateMismatch": False,
        "stateMismatchMessage": "",
    }


def match_related_schemes(
    *,
    extracted_text: str,
    selected_state: str,
    detected_state: str,
    is_central: bool,
    document_category: str,
) -> List[Dict[str, Any]]:
    all_schemes = db.government_schemes.list_all()
    allowlist = {str(s.get("official_application_url") or "").strip() for s in all_schemes}
    text_lower = f"{extracted_text} {document_category}".lower()

    if is_central:
        target_state = "Central Government"
    elif detected_state in ("Karnataka", "Andhra Pradesh", "Tamil Nadu", "Kerala"):
        target_state = detected_state
    else:
        target_state = selected_state

    matched: List[Dict[str, Any]] = []
    for scheme in all_schemes:
        app_url = str(scheme.get("official_application_url") or "").strip()
        if not app_url or app_url not in allowlist:
            continue

        applicability = scheme.get("applicability")
        if applicability != "Central Government" and applicability != target_state:
            continue

        kw_hits = sum(
            1
            for kw in (scheme.get("related_keywords") or [])
            if str(kw).lower() in text_lower
        )
        if kw_hits >= 2 or (kw_hits >= 1 and applicability == target_state):
            matched.append(
                {
                    "id": scheme["id"],
                    "scheme_name": scheme["scheme_name"],
                    "applicability": scheme["applicability"],
                    "responsible_department": scheme["responsible_department"],
                    "eligibility_conditions": scheme["eligibility_conditions"],
                    "required_documents": scheme.get("required_documents") or [],
                    "application_procedure": scheme["application_procedure"],
                    "benefits": scheme["benefits"],
                    "important_dates": scheme["important_dates"],
                    "official_application_url": app_url,
                    "official_source": scheme["official_source"],
                    "last_verified_date": scheme["last_verified_date"],
                }
            )

    return matched[:2]
