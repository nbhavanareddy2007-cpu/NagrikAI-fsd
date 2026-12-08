from __future__ import annotations

import base64
import io
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol

import fitz  # PyMuPDF
import httpx
from PIL import Image

from app.config import get_settings
from app.services.llm_provider import AI_TIMEOUT_SECONDS
from app.utils.text_metrics import detect_scripts, evaluate_text_metrics

logger = logging.getLogger("nagrikai.ocr")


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


class VisionOcrProvider(Protocol):
    name: str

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
            response = client.models.generate_content(
                model=self.model,
                contents=[
                    types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
                    prompt,
                ],
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=schema,
                ),
            )
            parsed = json.loads(response.text or "{}")
            allowed = {"high", "partial", "low", "empty", "unreadable"}
            quality = parsed.get("quality", "")
            if quality not in allowed:
                quality = "partial" if parsed.get("readable") else "unreadable"
            return {
                "readable": bool(parsed.get("readable")),
                "quality": quality,
                "extracted_text": str(parsed.get("extracted_text") or "").strip(),
                "page_count": max(1, int(parsed.get("page_count") or 1)),
                "readable_pages": max(
                    0, int(parsed.get("readable_pages") or (1 if parsed.get("readable") else 0))
                ),
                "reason": str(parsed.get("reason") or "").strip(),
                "source_method": "gemini_vision_ocr",
            }
        except Exception as exc:
            logger.warning("Gemini Vision OCR warning: %s", exc)
            return None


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
            with httpx.Client(timeout=20.0) as client:
                resp = client.post(
                    url, headers={"x-goog-api-key": self.api_key}, json=payload
                )
                resp.raise_for_status()
                body = resp.json()
            text = (
                body.get("responses", [{}])[0]
                .get("fullTextAnnotation", {})
                .get("text", "")
                .strip()
            )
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
        except Exception as exc:
            logger.warning("Google Cloud Vision OCR warning: %s", exc)
            return None


class OptionalTesseractOcrProvider:
    """Strictly optional OCR provider. Never fails startup if pytesseract is absent."""

    name = "tesseract"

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
        except Exception as exc:
            logger.warning("Optional Tesseract OCR warning: %s", exc)
            return None


def _run_modular_image_ocr(
    file_bytes: bytes, mime_type: str, warnings: List[str]
) -> Optional[Dict[str, Any]]:
    settings = get_settings()
    mode = (settings.ocr_provider or "auto").strip().lower()

    providers: List[Any] = []
    if mode == "google_cloud_vision":
        providers = [GoogleCloudVisionOcrProvider()]
    elif mode == "gemini_vision":
        providers = [GeminiVisionOcrProvider()]
    elif mode == "tesseract":
        providers = [OptionalTesseractOcrProvider()]
    else:
        # Modular 'auto' cascade: Google Cloud Vision (if key set) -> Gemini Vision (if key set) -> Optional Tesseract
        gcv = GoogleCloudVisionOcrProvider()
        gem = GeminiVisionOcrProvider()
        tess = OptionalTesseractOcrProvider()
        if gcv.is_configured():
            providers.append(gcv)
        if gem.is_configured():
            providers.append(gem)
        providers.append(tess)

    for provider in providers:
        res = provider.extract_from_image_bytes(file_bytes, mime_type)
        if res is not None:
            if res.get("readable") or len(providers) == 1:
                return res
            if res.get("reason"):
                warnings.append(str(res["reason"]))

    return None


def _rasterize_pdf_pages_for_ocr(pdf_doc: fitz.Document, max_pages: int = 5) -> List[bytes]:
    rendered: List[bytes] = []
    zoom_matrix = fitz.Matrix(2.0, 2.0)  # 144 DPI crisp render in memory
    for page_idx in range(min(len(pdf_doc), max_pages)):
        page = pdf_doc[page_idx]
        pix = page.get_pixmap(matrix=zoom_matrix, alpha=False)
        rendered.append(pix.tobytes("png"))
    return rendered


def extract_and_validate_document(
    file_bytes: bytes, mime_type: str
) -> OcrExtractionResult:
    """
    Extracts text strictly in-memory without writing uploaded files to disk.
    Uses PyMuPDF (`fitz`) for PDF text extraction and rasterizes scanned PDFs
    through the modular OCR provider pipeline.
    """
    warnings: List[str] = []
    is_pdf = mime_type == "application/pdf"

    if is_pdf:
        pdf_doc: Optional[fitz.Document] = None
        try:
            pdf_doc = fitz.open(stream=file_bytes, filetype="pdf")
            page_count = max(1, len(pdf_doc))
            readable_pages = 0
            page_texts: List[str] = []

            for idx, page in enumerate(pdf_doc):
                p_text = (page.get_text("text") or "").strip()
                p_metrics = evaluate_text_metrics(p_text)
                if p_metrics["alnumOrIndicChars"] >= 20:
                    readable_pages += 1
                else:
                    warnings.append(
                        f"Page {idx + 1} contained little or no embedded selectable text."
                    )
                if p_text:
                    page_texts.append(f"--- Page {idx + 1} ---\n{p_text}")

            combined_text = "\n\n".join(page_texts).strip()
            metrics = evaluate_text_metrics(combined_text)

            if (
                metrics["alnumOrIndicChars"] >= 40
                and metrics["wordCount"] >= 6
                and metrics["garbageRatio"] < 0.35
            ):
                quality = "partial" if 0 < readable_pages < page_count else "high"
                if quality == "partial":
                    warnings.append(
                        f"Only {readable_pages} of {page_count} pages had readable text. Analysis is based on readable pages only."
                    )
                return OcrExtractionResult(
                    extracted_text=combined_text,
                    ocr_quality=quality,
                    confidence_score=94 if quality == "high" else 72,
                    page_count=page_count,
                    readable_pages=max(1, readable_pages),
                    source_method="pymupdf_pdf_text",
                    detected_scripts=detect_scripts(combined_text),
                    warnings=warnings,
                    is_readable=True,
                )

            # Scanned PDF path: rasterize pages via PyMuPDF and pass to modular Vision/OCR provider
            page_images = _rasterize_pdf_pages_for_ocr(pdf_doc)
            ocr_texts: List[str] = []
            ocr_readable_pages = 0
            used_method = "pdf_vision_ocr"
            last_quality = "unreadable"

            for idx, img_bytes in enumerate(page_images):
                vis = _run_modular_image_ocr(img_bytes, "image/png", warnings)
                if vis and vis.get("readable"):
                    txt = str(vis.get("extracted_text") or "").strip()
                    if evaluate_text_metrics(txt)["alnumOrIndicChars"] >= 15:
                        ocr_readable_pages += 1
                        ocr_texts.append(f"--- Page {idx + 1} ---\n{txt}")
                        used_method = str(vis.get("source_method") or used_method)
                        last_quality = str(vis.get("quality") or "partial")

            merged_ocr = "\n\n".join(ocr_texts).strip()
            if (
                merged_ocr
                and evaluate_text_metrics(merged_ocr)["alnumOrIndicChars"] >= 25
            ):
                quality = (
                    "partial"
                    if (ocr_readable_pages < page_count or last_quality == "partial")
                    else "high"
                )
                return OcrExtractionResult(
                    extracted_text=merged_ocr,
                    ocr_quality=quality,
                    confidence_score=86 if quality == "high" else 68,
                    page_count=page_count,
                    readable_pages=max(1, ocr_readable_pages),
                    source_method=used_method,
                    detected_scripts=detect_scripts(merged_ocr),
                    warnings=warnings,
                    is_readable=True,
                )

            empty_or_unreadable = "empty" if metrics["totalChars"] == 0 else "unreadable"
            return OcrExtractionResult(
                extracted_text="",
                ocr_quality=empty_or_unreadable,
                confidence_score=0,
                page_count=page_count,
                readable_pages=0,
                source_method="pymupdf_pdf_text",
                detected_scripts=[],
                warnings=warnings or ["No readable text could be extracted from this PDF."],
                is_readable=False,
                failure_message="Unable to read this document accurately. Please upload a clearer PDF or image.",
            )
        except Exception as exc:
            return OcrExtractionResult(
                extracted_text="",
                ocr_quality="unreadable",
                confidence_score=0,
                page_count=1,
                readable_pages=0,
                source_method="pymupdf_pdf_text",
                detected_scripts=[],
                warnings=[f"PDF parsing failed: {exc}"],
                is_readable=False,
                failure_message="Unable to read this document accurately. Please upload a clearer PDF or image.",
            )
        finally:
            if pdf_doc is not None:
                try:
                    pdf_doc.close()
                except Exception:
                    pass

    # Image OCR path (JPG, JPEG, PNG)
    ocr_res = _run_modular_image_ocr(file_bytes, mime_type, warnings)
    if ocr_res and ocr_res.get("readable"):
        text = str(ocr_res.get("extracted_text") or "").strip()
        metrics = evaluate_text_metrics(text)
        if metrics["alnumOrIndicChars"] >= 25 and metrics["wordCount"] >= 4:
            quality = str(ocr_res.get("quality") or "high")
            if quality not in ("high", "partial", "low"):
                quality = "partial"
            if quality == "partial" and ocr_res.get("reason"):
                warnings.append(str(ocr_res["reason"]))
            return OcrExtractionResult(
                extracted_text=text,
                ocr_quality=quality,
                confidence_score=88 if quality == "high" else 65,
                page_count=1,
                readable_pages=1,
                source_method=str(ocr_res.get("source_method") or "modular_vision_ocr"),
                detected_scripts=detect_scripts(text),
                warnings=warnings,
                is_readable=True,
            )

    return OcrExtractionResult(
        extracted_text="",
        ocr_quality=str((ocr_res or {}).get("quality") or "unreadable"),
        confidence_score=0,
        page_count=1,
        readable_pages=0,
        source_method=str((ocr_res or {}).get("source_method") or "modular_ocr"),
        detected_scripts=[],
        warnings=warnings
        or ["No configured OCR provider could extract readable text. Verify OCR_PROVIDER and API keys."],
        is_readable=False,
        failure_message="Unable to read this document accurately. Please upload a clearer PDF or image.",
    )
