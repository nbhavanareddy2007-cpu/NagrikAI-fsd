from __future__ import annotations

import re
from typing import Dict, List


_VALID_CHAR_RE = re.compile(
    r"[A-Za-z0-9\u0900-\u097F\u0C80-\u0CFF\u0D00-\u0D7F\u0C00-\u0C7F\u0B80-\u0BFF]"
)
_WEIRD_CHAR_RE = re.compile(
    r"[^\w\s.,:/()\-\u0900-\u097F\u0C80-\u0CFF\u0D00-\u0D7F\u0C00-\u0C7F\u0B80-\u0BFF₹%@#&+]"
)


def evaluate_text_metrics(text: str) -> Dict[str, float | int]:
    cleaned = re.sub(r"\s+", " ", text or "").strip()
    total_chars = len(cleaned)
    alnum_or_indic = len(_VALID_CHAR_RE.findall(cleaned))
    words = [w for w in cleaned.split(" ") if len(w) >= 2]
    weird_count = len(_WEIRD_CHAR_RE.findall(cleaned))
    garbage_ratio = (weird_count / total_chars) if total_chars > 0 else 1.0
    return {
        "totalChars": total_chars,
        "alnumOrIndicChars": alnum_or_indic,
        "wordCount": len(words),
        "garbageRatio": garbage_ratio,
    }


def detect_scripts(text: str) -> List[str]:
    scripts: List[str] = []
    if re.search(r"[A-Za-z]", text):
        scripts.append("English/Latin")
    if re.search(r"[\u0C80-\u0CFF]", text):
        scripts.append("Kannada")
    if re.search(r"[\u0D00-\u0D7F]", text):
        scripts.append("Malayalam")
    if re.search(r"[\u0C00-\u0C7F]", text):
        scripts.append("Telugu")
    if re.search(r"[\u0B80-\u0BFF]", text):
        scripts.append("Tamil")
    if re.search(r"[\u0900-\u097F]", text):
        scripts.append("Hindi/Devanagari")
    return scripts if scripts else ["Unknown"]
