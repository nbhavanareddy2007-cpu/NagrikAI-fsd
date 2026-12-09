from __future__ import annotations

import base64
import io
import json
import logging
import re
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol, Tuple

import httpx
import pymupdf
from PIL import Image

from app.config import get_settings
from app.services.llm_provider import (
    AI_TIMEOUT_SECONDS,
    AiServiceUnavailable,
    LlmConfigurationError,
    gemini_generate,
    gemini_models,
    is_transient_error,
)
from app.utils.text_metrics import detect_scripts, evaluate_text_metrics

logger = logging.getLogger("nagrikai.ocr")

# Unknown glyphs become U+FFFD instead of raw glyph ids, so broken fonts are detectable.
_PDF_TEXT_FLAGS = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE
# Rendered pages are sized for OCR, not for print: big enough to read small print,
# small enough for memory and for the AI provider's request limits.
_OCR_TARGET_LONG_SIDE_PX = 2000
_OCR_JPEG_QUALITY = 85
_OCR_WORKERS = 3
_PAGE_MIN_CHARS = 20  # fewer alphanumeric characters than this: no usable text layer
_SPARSE_TEXT_CHARS = 300  # a mostly-image page with less text than this is a scan with a stamp/footer
_IMAGE_COVERAGE_FOR_SCAN = 0.5
_XFA_PLACEHOLDER_RE = re.compile(
    r"if this message is not eventually replaced by the proper contents of the document",
    re.IGNORECASE,
)


@dataclass
class OcrExtractionResult:
    extracted_text: str
    ocr_quality: str  # 'high' | 'partial' | 'low' | 'empty' | 'unreadable'
    confidence_score: int
    page_count: int
    readable_pages: int
    source_method: str
    detected_scripts: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    is_readable: bool = False
    failure_message: Optional[str] = None


class DocumentRejected(Exception):
    """The file itself cannot be analysed as uploaded; `code` tells the user what to do."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class OcrNotConfigured(LlmConfigurationError):
    """A scanned document needs OCR, but no OCR provider is configured."""


class OcrServiceUnavailable(AiServiceUnavailable):
    """OCR failed because the provider was busy or unreachable, not because of the document."""


class OcrProviderError(Exception):
    def __init__(self, message: str, transient: bool, code: str = "ai_busy") -> None:
        super().__init__(message)
        self.transient = transient
        self.code = code  # why it failed, for the user-facing message


def _service_unavailable(message: str, errors: List["OcrProviderError"]) -> OcrServiceUnavailable:
    codes = [err.code for err in errors if err.transient]
    return OcrServiceUnavailable(message, code=codes[0] if codes else "ai_busy")


class VisionOcrProvider(Protocol):
    name: str

    def is_configured(self) -> bool:
        ...

    def extract_from_image_bytes(
        self, image_bytes: bytes, mime_type: str
    ) -> Optional[Dict[str, Any]]:
        ...


class GeminiVisionOcrProvider:
    name = "gemini_vision"

    def __init__(self) -> None:
        settings = get_settings()
        self.api_key = settings.gemini_api_key.strip()
        self.model = settings.gemini_model.strip()

    def is_configured(self) -> bool:
        return bool(
            self.api_key and self.api_key != "MY_GEMINI_API_KEY" and self.model
        )

    def extract_from_image_bytes(
        self, image_bytes: bytes, mime_type: str
    ) -> Optional[Dict[str, Any]]:
        if not self.is_configured():
            return None

        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(timeout=AI_TIMEOUT_SECONDS * 1000),
        )
        prompt = (
            "Perform strict OCR transcription and legibility assessment on this document. "
            "Transcribe ONLY clearly readable headings, paragraphs, numbers, dates, tables, and stamps. "
            "NEVER guess, invent, or hallucinate blurred, cropped, or missing text. "
            'If the file is blank, heavily blurred, out-of-focus, or unreadable, set readable=false and quality="unreadable" or "empty". '
            'If only some areas are readable, set quality="partial" and state which parts were unclear in reason.'
        )

        schema = {
            "type": "OBJECT",
            "properties": {
                "readable": {"type": "BOOLEAN"},
                "quality": {"type": "STRING"},
                "extracted_text": {"type": "STRING"},
                "page_count": {"type": "INTEGER"},
                "readable_pages": {"type": "INTEGER"},
                "reason": {"type": "STRING"},
            },
            "required": [
                "readable",
                "quality",
                "extracted_text",
                "page_count",
                "readable_pages",
                "reason",
            ],
        }

        try:
            raw = gemini_generate(
                client,
                gemini_models(),
                contents=[
                    types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                ),
                expect_json=True,
                purpose="text recognition",
            )
        except LlmConfigurationError:
            raise  # a rejected key is a setup problem, not an unreadable page
        except AiServiceUnavailable as exc:
            raise OcrProviderError(str(exc), transient=True, code=exc.code) from exc
        except Exception as exc:
            raise OcrProviderError(str(exc), transient=is_transient_error(exc)) from exc

        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise OcrProviderError("Gemini Vision returned an unexpected answer.", transient=True)
        allowed = {"high", "partial", "low", "empty", "unreadable"}
        quality = parsed.get("quality", "")
        if quality not in allowed:
            quality = "partial" if parsed.get("readable") else "unreadable"
        try:
            readable_pages = int(parsed.get("readable_pages") or 0)
        except (TypeError, ValueError):
            readable_pages = 0
        return {
            "readable": bool(parsed.get("readable")),
            "quality": quality,
            "extracted_text": str(parsed.get("extracted_text") or "").strip(),
            "page_count": 1,
            "readable_pages": max(readable_pages, 1 if parsed.get("readable") else 0),
            "reason": str(parsed.get("reason") or "").strip(),
            "source_method": "gemini_vision_ocr",
        }


class GoogleCloudVisionOcrProvider:
    name = "google_cloud_vision"

    def __init__(self) -> None:
        settings = get_settings()
        self.api_key = settings.google_cloud_vision_api_key.strip()

    def is_configured(self) -> bool:
        return bool(self.api_key)

    def extract_from_image_bytes(
        self, image_bytes: bytes, mime_type: str
    ) -> Optional[Dict[str, Any]]:
        if not self.is_configured():
            return None

        encoded = base64.b64encode(image_bytes).decode("ascii")
        # Key goes in a header, not the URL, so it never appears in error messages or logs.
        url = "https://vision.googleapis.com/v1/images:annotate"
        payload = {
            "requests": [
                {
                    "image": {"content": encoded},
                    "features": [{"type": "DOCUMENT_TEXT_DETECTION"}],
                }
            ]
        }
        try:
            with httpx.Client(timeout=30.0) as client:
                resp = client.post(
                    url, headers={"x-goog-api-key": self.api_key}, json=payload
                )
                resp.raise_for_status()
                body = resp.json()
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            if status in (401, 403):
                raise LlmConfigurationError(
                    f"Google Cloud Vision rejected GOOGLE_CLOUD_VISION_API_KEY (HTTP {status}).",
                    code="ai_permission_denied" if status == 403 else "ai_key_invalid",
                ) from exc
            raise OcrProviderError(
                f"Google Cloud Vision HTTP {status}",
                transient=status == 429 or status >= 500,
                code="ai_quota_exceeded" if status == 429 else "ai_busy",
            ) from exc
        except (httpx.TransportError, ValueError) as exc:
            raise OcrProviderError(f"Google Cloud Vision request failed: {exc}", transient=True) from exc

        first = (body.get("responses") or [{}])[0]
        if first.get("error"):
            raise OcrProviderError(
                f"Google Cloud Vision error: {first['error'].get('message', '')}", transient=False
            )
        text = str(first.get("fullTextAnnotation", {}).get("text", "")).strip()
        metrics = evaluate_text_metrics(text)
        readable = metrics["alnumOrIndicChars"] >= 25
        quality = "high" if readable and metrics["garbageRatio"] < 0.25 else ("partial" if readable else "unreadable")
        return {
            "readable": readable,
            "quality": quality,
            "extracted_text": text,
            "page_count": 1,
            "readable_pages": 1 if readable else 0,
            "reason": "" if readable else "Google Cloud Vision could not detect legible text.",
            "source_method": "google_cloud_vision_ocr",
        }


class OptionalTesseractOcrProvider:
    """Strictly optional OCR provider. Never fails startup if pytesseract is absent."""

    name = "tesseract"

    def is_configured(self) -> bool:
        try:
            import pytesseract  # type: ignore  # noqa: F401
        except ImportError:
            return False
        return True

    def extract_from_image_bytes(
        self, image_bytes: bytes, mime_type: str
    ) -> Optional[Dict[str, Any]]:
        try:
            import pytesseract  # type: ignore
        except ImportError:
            logger.info("pytesseract is not installed; skipping optional Tesseract OCR.")
            return None

        settings = get_settings()
        if settings.tesseract_cmd.strip():
            pytesseract.pytesseract.tesseract_cmd = settings.tesseract_cmd.strip()

        try:
            img = Image.open(io.BytesIO(image_bytes))
            text = (pytesseract.image_to_string(img, lang=settings.tesseract_lang) or "").strip()
        except Exception as exc:
            raise OcrProviderError(f"Tesseract failed: {exc}", transient=False) from exc
        metrics = evaluate_text_metrics(text)
        readable = (
            metrics["alnumOrIndicChars"] >= 25
            and metrics["wordCount"] >= 5
            and metrics["garbageRatio"] < 0.4
        )
        return {
            "readable": readable,
            "quality": "high" if readable and metrics["wordCount"] >= 20 else ("partial" if readable else "unreadable"),
            "extracted_text": text,
            "page_count": 1,
            "readable_pages": 1 if readable else 0,
            "reason": "" if readable else "Tesseract extracted insufficient legible text.",
            "source_method": "tesseract_ocr",
        }


def _configured_ocr_providers() -> List[Any]:
    """OCR providers to try, in order. Raises OcrNotConfigured when there are none."""
    mode = (get_settings().ocr_provider or "auto").strip().lower()
    by_mode = {
        "google_cloud_vision": [GoogleCloudVisionOcrProvider()],
        "gemini_vision": [GeminiVisionOcrProvider()],
        "tesseract": [OptionalTesseractOcrProvider()],
    }
    # 'auto' cascade: Google Cloud Vision -> Gemini Vision -> optional Tesseract
    candidates = by_mode.get(
        mode,
        [GoogleCloudVisionOcrProvider(), GeminiVisionOcrProvider(), OptionalTesseractOcrProvider()],
    )
    providers = [p for p in candidates if p.is_configured()]
    if not providers:
        raise OcrNotConfigured(
            "This document is scanned and needs OCR, but no OCR provider is configured "
            f"(OCR_PROVIDER={mode}). Set GEMINI_API_KEY and GEMINI_MODEL, or "
            "GOOGLE_CLOUD_VISION_API_KEY, in .env."
        )
    return providers


def _run_image_ocr(
    providers: List[Any], image_bytes: bytes, mime_type: str
) -> Tuple[Optional[Dict[str, Any]], List[OcrProviderError]]:
    """First readable result from the providers, else the first unreadable one, plus errors."""
    errors: List[OcrProviderError] = []
    first_unreadable: Optional[Dict[str, Any]] = None
    for provider in providers:
        try:
            res = provider.extract_from_image_bytes(image_bytes, mime_type)
        except OcrProviderError as exc:
            logger.warning("%s OCR failed: %s", provider.name, exc)
            errors.append(exc)
            continue
        except LlmConfigurationError:
            raise
        except Exception as exc:  # a provider bug must not hide the other providers
            logger.exception("%s OCR raised unexpectedly", provider.name)
            errors.append(OcrProviderError(str(exc), transient=False))
            continue
        if res is None:
            continue
        if res.get("readable"):
            return res, errors
        first_unreadable = first_unreadable or res
    return first_unreadable, errors


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", text)).casefold().strip()


def _usable_ocr_text(res: Optional[Dict[str, Any]], min_chars: int = 15) -> str:
    if not res or not res.get("readable"):
        return ""
    text = str(res.get("extracted_text") or "").strip()
    return text if evaluate_text_metrics(text)["alnumOrIndicChars"] >= min_chars else ""


def _looks_garbled(text: str) -> bool:
    """
    True when an embedded text layer is not real text: unmapped glyphs (U+FFFD,
    private-use or control characters), or legacy non-Unicode Indic fonts such as
    Nudi/Baraha, whose Kannada/Telugu glyphs extract as accented Latin letters
    ("¸ÀPÁðgÀ"). Such pages must be read from their image instead.
    """
    chars = [c for c in text if not c.isspace()]
    if not chars:
        return False
    unknown = sum(
        1
        for c in chars
        if c == "�"
        or unicodedata.category(c) in ("Co", "Cn", "Cc")
        or (unicodedata.category(c) == "Cf" and c not in "‌‍­")
    )
    if unknown / len(chars) > 0.05:
        return True
    letters = [c for c in chars if c.isalpha()]
    if len(letters) < 20:
        return False
    accented_latin = sum(1 for c in letters if "À" <= c <= "ɏ")
    other_script = sum(
        1
        for c in letters
        if not (c.isascii() or "À" <= c <= "ɏ" or "ऀ" <= c <= "෿")
    )
    return accented_latin / len(letters) > 0.2 or other_script / len(letters) > 0.2


def _image_coverage(page: pymupdf.Page) -> float:
    page_area = page.rect.get_area()
    if page_area <= 0:
        return 0.0
    covered = 0.0
    try:
        for info in page.get_image_info():
            box = pymupdf.Rect(info["bbox"]) & page.rect
            if not box.is_empty:
                covered += box.get_area()
    except Exception:
        return 0.0
    return min(1.0, covered / page_area)


def _render_page_for_ocr(page: pymupdf.Page) -> bytes:
    """JPEG of the page with its long side near 2000 px, whatever the page size."""
    long_side = max(page.rect.width, page.rect.height)
    if long_side <= 0:
        raise ValueError("page has no size")
    zoom = max(0.1, min(4.0, _OCR_TARGET_LONG_SIDE_PX / long_side))
    pix = page.get_pixmap(
        matrix=pymupdf.Matrix(zoom, zoom), alpha=False, colorspace=pymupdf.csRGB
    )
    return pix.tobytes("jpeg", jpg_quality=_OCR_JPEG_QUALITY)


def _is_blank_page(page: pymupdf.Page) -> bool:
    """A page with nothing printed on it (no text, no images, a single colour)."""
    try:
        return page.get_pixmap(matrix=pymupdf.Matrix(0.2, 0.2), alpha=False).is_unicolor
    except Exception:
        return False


def _has_enough_text(text: str) -> bool:
    metrics = evaluate_text_metrics(text)
    return (
        metrics["alnumOrIndicChars"] >= 25
        and metrics["wordCount"] >= 4
        and metrics["garbageRatio"] < 0.35
    )


def _open_pdf(file_bytes: bytes, password: str) -> pymupdf.Document:
    try:
        doc = pymupdf.open(stream=file_bytes, filetype="pdf")
    except Exception as exc:
        logger.info("PDF could not be opened: %s", exc)
        raise DocumentRejected(
            "pdf_damaged",
            "This PDF file seems damaged or incomplete. Download it again and re-upload it.",
        ) from exc
    if doc.needs_pass:
        if not password:
            doc.close()
            raise DocumentRejected(
                "pdf_password_required",
                "This PDF is password-protected. Enter its password to analyse it.",
            )
        if not doc.authenticate(password):
            doc.close()
            raise DocumentRejected(
                "pdf_password_incorrect",
                "The PDF password is incorrect. Check it and try again.",
            )
    if len(doc) == 0:
        doc.close()
        raise DocumentRejected(
            "pdf_damaged",
            "This PDF has no pages. Download it again and re-upload it.",
        )
    return doc


def _extract_pdf(file_bytes: bytes, password: str) -> OcrExtractionResult:
    doc = _open_pdf(file_bytes, password)
    try:
        page_count = len(doc)
        warnings: List[str] = []
        page_texts: Dict[int, str] = {}  # usable text per page (0-based)
        fallback_texts: Dict[int, str] = {}  # embedded text to keep if OCR of the page fails
        needs_ocr: List[int] = []
        blank_pages = 0

        for idx in range(page_count):
            try:
                page = doc[idx]
                text = (page.get_text("text", flags=_PDF_TEXT_FLAGS) or "").strip()
                coverage = _image_coverage(page)
            except Exception as exc:
                # One damaged page must not fail the whole document: try reading its image.
                logger.info("Text extraction failed on page %d: %s", idx + 1, exc)
                needs_ocr.append(idx)
                continue
            chars = evaluate_text_metrics(text)["alnumOrIndicChars"]
            if not text and coverage == 0 and _is_blank_page(page):
                blank_pages += 1
            elif chars < _PAGE_MIN_CHARS or _looks_garbled(text):
                needs_ocr.append(idx)
            elif coverage >= _IMAGE_COVERAGE_FOR_SCAN and chars < _SPARSE_TEXT_CHARS:
                # A scanned page whose only text is a stamp, signature or footer.
                needs_ocr.append(idx)
                fallback_texts[idx] = text
            else:
                page_texts[idx] = text

        embedded = "\n".join(page_texts.values()) or "\n".join(fallback_texts.values())
        if _XFA_PLACEHOLDER_RE.search(embedded):
            raise DocumentRejected(
                "pdf_xfa_form",
                "This is a dynamic (XFA) PDF form whose content cannot be extracted. Open it in "
                "Adobe Reader and print it to a new PDF, or upload a screenshot instead.",
            )

        ocr_methods: List[str] = []
        busy_pages: List[int] = []
        busy_errors: List[OcrProviderError] = []
        partial_ocr = False
        if needs_ocr:
            max_pages = max(1, get_settings().ocr_max_pages)
            if len(needs_ocr) > max_pages:
                warnings.append(
                    f"Only the first {max_pages} of {len(needs_ocr)} scanned pages were read; "
                    "split the PDF to analyse the rest."
                )
            to_read = needs_ocr[:max_pages]
            try:
                providers = _configured_ocr_providers()
            except OcrNotConfigured:
                # Without OCR the text pages can still be analysed on their own.
                if not _has_enough_text("\n".join(page_texts.values())):
                    raise
                warnings.append(
                    f"{len(needs_ocr)} scanned page(s) were skipped because no OCR provider is configured."
                )
                to_read = []
            futures = {}
            with ThreadPoolExecutor(max_workers=_OCR_WORKERS) as pool:
                for idx in to_read:
                    try:
                        # Rendering stays on this thread: PyMuPDF documents are not thread-safe.
                        image = _render_page_for_ocr(doc[idx])
                    except Exception as exc:
                        logger.info("Rendering failed on page %d: %s", idx + 1, exc)
                        warnings.append(f"Page {idx + 1} could not be rendered for reading.")
                        continue
                    futures[idx] = pool.submit(_run_image_ocr, providers, image, "image/jpeg")
                for idx, future in futures.items():
                    res, errors = future.result()
                    text = _usable_ocr_text(res)
                    if text:
                        stamp = fallback_texts.get(idx, "")
                        if stamp and _squash(stamp) not in _squash(text):
                            text = f"{text}\n{stamp}"  # keep a stamp/footer the OCR missed
                        page_texts[idx] = text
                        ocr_methods.append(str(res.get("source_method") or "vision_ocr"))
                        if res.get("quality") in ("partial", "low"):
                            partial_ocr = True
                            if res.get("reason"):
                                warnings.append(f"Page {idx + 1}: {res['reason']}")
                    elif any(err.transient for err in errors):
                        busy_pages.append(idx)
                        busy_errors.extend(errors)
                    elif idx in fallback_texts:
                        page_texts[idx] = fallback_texts[idx]
                    else:
                        reason = (res or {}).get("reason") or "it appears blank or illegible"
                        warnings.append(f"Page {idx + 1} could not be read: {reason}")
            for idx in needs_ocr:
                if idx not in futures and idx in fallback_texts:
                    page_texts[idx] = fallback_texts[idx]

        if busy_pages:
            # Retries already happened. A partial reading could miss the very page with
            # the deadline, so ask the user to try again rather than guess.
            raise _service_unavailable(
                f"OCR provider unavailable for page(s) {', '.join(str(i + 1) for i in busy_pages)}.",
                busy_errors,
            )

        combined = "\n\n".join(
            f"--- Page {idx + 1} ---\n{page_texts[idx]}" for idx in sorted(page_texts)
        ).strip()
        if not _has_enough_text(combined):
            return OcrExtractionResult(
                extracted_text="",
                ocr_quality="empty" if not combined else "unreadable",
                confidence_score=0,
                page_count=page_count,
                readable_pages=0,
                source_method="pymupdf_pdf_text",
                warnings=warnings or ["No readable text could be found in this PDF."],
                is_readable=False,
                failure_message="Unable to read this document accurately. Please upload a clearer PDF or image.",
            )

        readable_pages = sum(
            1
            for text in page_texts.values()
            if evaluate_text_metrics(text)["alnumOrIndicChars"] >= 15
        )
        printed_pages = page_count - blank_pages  # blank pages are not missing content
        quality = "high" if readable_pages >= printed_pages and not partial_ocr else "partial"
        if readable_pages < printed_pages:
            warnings.append(
                f"Only {readable_pages} of {printed_pages} printed pages had readable text. "
                "Analysis is based on readable pages only."
            )
        methods = (["pymupdf_pdf_text"] if len(ocr_methods) < len(page_texts) else []) + sorted(
            set(ocr_methods)
        )
        if quality == "high":
            confidence = 86 if ocr_methods else 94
        else:
            confidence = 68 if ocr_methods else 72
        return OcrExtractionResult(
            extracted_text=combined,
            ocr_quality=quality,
            confidence_score=confidence,
            page_count=page_count,
            readable_pages=max(1, readable_pages),
            source_method="+".join(methods),
            detected_scripts=detect_scripts(combined),
            warnings=warnings,
            is_readable=True,
        )
    finally:
        doc.close()


def _extract_image(file_bytes: bytes, mime_type: str) -> OcrExtractionResult:
    try:
        with Image.open(io.BytesIO(file_bytes)) as img:
            img.verify()
    except Exception as exc:
        raise DocumentRejected(
            "file_damaged",
            "This image file seems damaged or incomplete. Take or download it again and re-upload it.",
        ) from exc

    warnings: List[str] = []
    res, errors = _run_image_ocr(_configured_ocr_providers(), file_bytes, mime_type)
    text = _usable_ocr_text(res, min_chars=25)
    if text and evaluate_text_metrics(text)["wordCount"] >= 4:
        quality = str(res.get("quality") or "high")
        if quality not in ("high", "partial", "low"):
            quality = "partial"
        if quality == "partial" and res.get("reason"):
            warnings.append(str(res["reason"]))
        return OcrExtractionResult(
            extracted_text=text,
            ocr_quality=quality,
            confidence_score=88 if quality == "high" else 65,
            page_count=1,
            readable_pages=1,
            source_method=str(res.get("source_method") or "modular_vision_ocr"),
            detected_scripts=detect_scripts(text),
            warnings=warnings,
            is_readable=True,
        )
    if any(err.transient for err in errors):
        raise _service_unavailable("OCR provider unavailable for the uploaded image.", errors)
    if res and res.get("reason"):
        warnings.append(str(res["reason"]))
    return OcrExtractionResult(
        extracted_text="",
        ocr_quality=str((res or {}).get("quality") or "unreadable"),
        confidence_score=0,
        page_count=1,
        readable_pages=0,
        source_method=str((res or {}).get("source_method") or "modular_ocr"),
        warnings=warnings or ["No readable text could be found in this image."],
        is_readable=False,
        failure_message="Unable to read this document accurately. Please upload a clearer PDF or image.",
    )


def extract_and_validate_document(
    file_bytes: bytes, mime_type: str, password: str = ""
) -> OcrExtractionResult:
    """
    Extracts text strictly in-memory without writing uploaded files to disk.
    PDF pages with a real text layer are read directly with PyMuPDF; scanned pages,
    pages whose text layer is garbled (legacy fonts) and scans carrying only a
    stamp or footer are rendered and read by the OCR provider.

    Raises DocumentRejected (password needed or wrong, damaged file, XFA form),
    OcrNotConfigured, or OcrServiceUnavailable when the OCR provider stays busy.
    """
    if mime_type == "application/pdf":
        return _extract_pdf(file_bytes, password)
    return _extract_image(file_bytes, mime_type)
