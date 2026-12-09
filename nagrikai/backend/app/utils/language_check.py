"""Checks that AI-written explanation text is really in the requested language.

Selecting Kannada does not guarantee the model answered in Kannada: an overloaded or
weaker model can return English (or another script) for some or all fields. This
measures the script of the main explanation fields so the pipeline can retry or fail
clearly instead of showing English under a Kannada label.
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, List, Optional

_SCRIPT_RE = {
    "English": re.compile(r"[A-Za-z]"),
    "Kannada": re.compile(r"[ಀ-೿]"),
    "Malayalam": re.compile(r"[ഀ-ൿ]"),
    "Telugu": re.compile(r"[ఀ-౿]"),
    "Tamil": re.compile(r"[஀-௿]"),
}
_LETTER_RE = re.compile(r"[A-Za-zऀ-෿]")
# URLs, domains, e-mail addresses and codes stay in Latin script in every language.
_KEEP_LATIN_RE = re.compile(
    r"https?://\S+|\b[\w.-]+@[\w.-]+\b|\b[\w-]+(?:\.[\w-]+)*\.(?:gov|nic|in|com|org|net)\b\S*"
    r"|\b[A-Z0-9]{2,}(?:[/-][A-Z0-9]+)+\b|\b[A-Z]{2,}\b"
)
_MIN_LETTERS = 12  # shorter texts (a name, a number) are not judged
_MIN_SHARE = 0.4  # official names may stay in English, but most of the prose must not


def script_share(text: str, language: str) -> Optional[float]:
    """Share of letters written in the language's script, ignoring URLs and codes.
    None when the text has too few letters to judge."""
    pattern = _SCRIPT_RE.get(language)
    if pattern is None:
        return None
    cleaned = _KEEP_LATIN_RE.sub(" ", str(text or ""))
    letters = _LETTER_RE.findall(cleaned)
    if len(letters) < _MIN_LETTERS:
        return None
    return len(pattern.findall(cleaned)) / len(letters)


def _join(items: Iterable[Any]) -> str:
    return " ".join(str(item) for item in items if item)


def explanation_fields(analysis: Dict[str, Any]) -> Dict[str, str]:
    """The prose a citizen reads and hears; labels, names and facts are left out."""
    dates = analysis.get("important_dates") or []
    sources = analysis.get("official_source_matches") or analysis.get("official_sources_text") or []
    return {
        "summary": str(analysis.get("summary") or ""),
        "why_received": str(analysis.get("why_received") or ""),
        "what_it_means": str(analysis.get("what_it_means") or ""),
        "required_actions": _join(analysis.get("required_actions") or []),
        "date_explanations": _join(d.get("explanation") for d in dates if isinstance(d, dict)),
        "official_source_notes": _join(
            f"{s.get('why_relevant') or ''} {s.get('what_to_verify') or ''}"
            for s in sources
            if isinstance(s, dict)
        ),
        "short_classification_message": str(analysis.get("short_classification_message") or ""),
    }


def language_problems(analysis: Dict[str, Any], language: str) -> List[str]:
    """Names of explanation fields that are mostly not in `language`."""
    problems = []
    for name, text in explanation_fields(analysis).items():
        share = script_share(text, language)
        if share is not None and share < _MIN_SHARE:
            problems.append(name)
    return problems


def is_in_language(text: str, language: str) -> bool:
    share = script_share(text, language)
    return share is None or share >= _MIN_SHARE
