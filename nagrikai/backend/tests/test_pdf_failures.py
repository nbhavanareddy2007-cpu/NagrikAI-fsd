"""Regression tests for the ways PDF analysis used to fail (one class per failure mode).

PDFs are built in memory with PyMuPDF; only the Gemini client is faked.
"""

import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pymupdf
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.config import Settings, env_overrides_ignored
from app.main import app
from app.services import llm_provider, ocr_service
from app.services.llm_provider import (
    AiServiceUnavailable,
    GeminiLlmProvider,
    LlmConfigurationError,
    parse_json_object,
)
from app.services.ocr_service import (
    DocumentRejected,
    OcrNotConfigured,
    OcrServiceUnavailable,
    _looks_garbled,
    extract_and_validate_document,
)
from app.services.security import get_current_user

NOTICE = (
    "Bruhat Bengaluru Mahanagara Palike - Revenue Department\n"
    "Property Tax Demand Notice No. BBMP/PT/2026/1234\n"
    "Last date for payment is 15/01/2027. Pay by 15/01/2027 to avoid penalty.\n"
)
OCR_TEXT = "Property Tax Demand Notice. Last date for payment is 15/01/2027. Pay by 15/01/2027."
# Kannada typed in the legacy Nudi font: the text layer holds accented Latin letters.
NUDI_TEXT = (
    "PÀ£ÁðlPÀ ¸ÀPÁðgÀ ªÀiÁ»w ¥ÀvÀæ ¸ÀASÉå 1234 ¥ÁªÀw¸À®Ä PÉÆ£ÉAiÀÄ ¢£ÁAPÀ "
    "zÀAqÀ vÀ¦à¸À®Ä ¸ÀªÀÄAiÀÄPÉÌ ¥ÁªÀw¹ D£ïè£ï ¥ÁªÀwUÁV ¸ÀA¥ÀQð¹"
)


def scan_jpeg(text=NOTICE, size=(1240, 1754)):
    img = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(img)
    for i, line in enumerate(text.splitlines()):
        draw.text((80, 120 + i * 40), line, fill="black")
    buf = io.BytesIO()
    img.save(buf, "JPEG")
    return buf.getvalue()


def build_pdf(*pages, **save_kwargs):
    """pages: ("text", str) | ("scan", jpeg_bytes[, (w, h)]) | ("scan+text", jpeg, str) | ("blank",)"""
    doc = pymupdf.open()
    for spec in pages:
        kind = spec[0]
        size = spec[2] if kind == "scan" and len(spec) > 2 else (595, 842)
        page = doc.new_page(width=size[0], height=size[1])
        if kind in ("scan", "scan+text"):
            page.insert_image(page.rect, stream=spec[1])
        if kind == "text":
            page.insert_textbox(pymupdf.Rect(40, 40, 555, 800), spec[1], fontsize=11)
        if kind == "scan+text":
            page.insert_text((30, 830), spec[2], fontsize=6)
    data = doc.tobytes(**save_kwargs)
    doc.close()
    return data


class FakeGemini:
    """Stands in for google.genai.Client; `script` lists what each call does."""

    calls = []
    script = []

    def __init__(self, *_args, **_kwargs):
        self.models = self

    def generate_content(self, model, contents, config=None):
        part = contents[0] if isinstance(contents, list) else None
        size = None
        if part is not None and getattr(part, "inline_data", None):
            size = Image.open(io.BytesIO(part.inline_data.data)).size
        FakeGemini.calls.append({"model": model, "size": size})
        action = FakeGemini.script.pop(0) if FakeGemini.script else "ocr"
        if action == "503":
            raise RuntimeError("503 UNAVAILABLE: The model is overloaded.")
        if action == "403":
            raise RuntimeError("403 PERMISSION_DENIED. {'error': {'message': 'Permission denied on the service.'}}")
        if action == "bad-key":
            raise RuntimeError("400 INVALID_ARGUMENT. API key not valid. Please pass a valid API key. "
                               "(key AIzaSyFAKEFAKEFAKEFAKEFAKEFAKEFAKE12)")
        if action == "404":
            raise RuntimeError("404 NOT_FOUND. This model is no longer available to new users.")
        if action == "429":
            raise RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota.")
        if action == "400":
            raise RuntimeError("400 INVALID_ARGUMENT: Request payload size exceeds the limit.")
        if action == "empty":
            return SimpleNamespace(text=None, candidates=[SimpleNamespace(finish_reason="RECITATION")])
        if action == "bad-json":
            return SimpleNamespace(text='{"summary": "cut off', candidates=[])
        if action == "ocr":
            body = {"readable": True, "quality": "high", "extracted_text": OCR_TEXT,
                    "page_count": 1, "readable_pages": 1, "reason": ""}
            return SimpleNamespace(text=json.dumps(body), candidates=[])
        return SimpleNamespace(text=action, candidates=[])  # literal answer text


def ocr_settings(**overrides):
    values = dict(gemini_api_key="test-key", gemini_model="primary", gemini_fallback_model="fallback",
                  google_cloud_vision_api_key="", ocr_provider="gemini_vision", ocr_max_pages=10,
                  tesseract_cmd="", tesseract_lang="eng", llm_provider="gemini")
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeGeminiTestCase(unittest.TestCase):
    settings_overrides = {}

    def setUp(self):
        FakeGemini.calls = []
        FakeGemini.script = []
        settings = ocr_settings(**self.settings_overrides)
        for p in (
            patch("google.genai.Client", FakeGemini),
            patch("app.services.ocr_service.get_settings", return_value=settings),
            patch("app.services.llm_provider.get_settings", return_value=settings),
            patch("app.services.llm_provider.time.sleep"),
        ):
            p.start()
            self.addCleanup(p.stop)

    def extract(self, data, password=""):
        return extract_and_validate_document(data, "application/pdf", password=password)


class PasswordProtectedPdfTests(FakeGeminiTestCase):
    """e-Aadhaar, ITR-V, e-PAN and bank statements open only with a password."""

    def setUp(self):
        super().setUp()
        self.pdf = build_pdf(("text", NOTICE), encryption=pymupdf.PDF_ENCRYPT_AES_256,
                             user_pw="ASHA1990", owner_pw="owner")

    def test_missing_and_wrong_passwords_are_reported_distinctly(self):
        for password, code in (("", "pdf_password_required"), ("asha1990", "pdf_password_incorrect")):
            with self.subTest(password=password):
                with self.assertRaises(DocumentRejected) as raised:
                    self.extract(self.pdf, password)
                self.assertEqual(raised.exception.code, code)

    def test_correct_password_opens_the_document(self):
        result = self.extract(self.pdf, "ASHA1990")
        self.assertTrue(result.is_readable)
        self.assertIn("15/01/2027", result.extracted_text)

    def test_owner_password_only_needs_no_password(self):
        pdf = build_pdf(("text", NOTICE), encryption=pymupdf.PDF_ENCRYPT_AES_256, owner_pw="owner",
                        permissions=pymupdf.PDF_PERM_PRINT)
        self.assertTrue(self.extract(pdf).is_readable)


class UnusableFileTests(FakeGeminiTestCase):
    def test_truncated_download_is_reported_as_damaged(self):
        pdf = build_pdf(("text", NOTICE))
        with self.assertRaises(DocumentRejected) as raised:
            self.extract(pdf[: len(pdf) // 3])
        self.assertEqual(raised.exception.code, "pdf_damaged")

    def test_xfa_placeholder_is_not_analysed_as_the_document(self):
        placeholder = ("Please wait...\nIf this message is not eventually replaced by the proper "
                       "contents of the document, your PDF viewer may not be able to display this "
                       "type of document. You can upgrade to the latest version of Adobe Reader.")
        with self.assertRaises(DocumentRejected) as raised:
            self.extract(build_pdf(("text", placeholder)))
        self.assertEqual(raised.exception.code, "pdf_xfa_form")

    def test_broken_image_is_reported_as_damaged(self):
        jpeg = scan_jpeg()
        with self.assertRaises(DocumentRejected) as raised:
            extract_and_validate_document(jpeg[:200], "image/jpeg")
        self.assertEqual(raised.exception.code, "file_damaged")


class PageNeedsOcrTests(FakeGeminiTestCase):
    def test_scanned_page_after_a_typed_cover_letter_is_read(self):
        cover = ("Covering letter. Please find the enclosed notice issued by the department. "
                 "Kindly refer to the attached page for the details and take necessary action.")
        result = self.extract(build_pdf(("text", cover), ("scan", scan_jpeg())))
        self.assertEqual(len(FakeGemini.calls), 1)
        self.assertIn("Covering letter", result.extracted_text)
        self.assertIn(OCR_TEXT, result.extracted_text)
        self.assertEqual((result.ocr_quality, result.readable_pages), ("high", 2))

    def test_scan_whose_only_text_is_a_signature_stamp_is_read_from_the_image(self):
        stamp = "Digitally signed by Revenue Officer, BBMP. Date: 2026.12.01 10:15:22 IST. Reason: Approved"
        result = self.extract(build_pdf(("scan+text", scan_jpeg(), stamp)))
        self.assertEqual(len(FakeGemini.calls), 1)
        self.assertIn(OCR_TEXT, result.extracted_text)

    def test_signature_text_is_kept_when_ocr_finds_nothing(self):
        stamp = "Digitally signed by Revenue Officer, BBMP. Date: 2026.12.01 10:15:22 IST. Reason: Approved"
        FakeGemini.script = [json.dumps({"readable": False, "quality": "unreadable", "extracted_text": "",
                                         "page_count": 1, "readable_pages": 0, "reason": "blurred"})]
        result = self.extract(build_pdf(("scan+text", scan_jpeg(), stamp)))
        self.assertIn("Digitally signed", result.extracted_text)

    def test_legacy_font_text_layer_is_replaced_by_ocr(self):
        result = self.extract(build_pdf(("text", NUDI_TEXT)))
        self.assertEqual(len(FakeGemini.calls), 1)
        self.assertNotIn("PÀ£", result.extracted_text)
        self.assertIn(OCR_TEXT, result.extracted_text)

    def test_digital_text_pdf_needs_no_ocr_and_blank_pages_are_ignored(self):
        result = self.extract(build_pdf(("text", NOTICE * 3), ("blank",)))
        self.assertEqual(FakeGemini.calls, [])
        self.assertEqual(result.ocr_quality, "high")

    def test_a_page_that_fails_text_extraction_does_not_fail_the_document(self):
        original = pymupdf.Page.get_text
        calls = {"n": 0}

        def flaky(page, *args, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("syntax error in content stream")
            return original(page, *args, **kwargs)

        with patch.object(pymupdf.Page, "get_text", flaky):
            result = self.extract(build_pdf(("text", NOTICE), ("text", NOTICE)))
        self.assertTrue(result.is_readable)
        self.assertEqual(len(FakeGemini.calls), 1)  # the broken page was read from its image


class GarbledTextDetectionTests(unittest.TestCase):
    def test_garbled_layers_are_detected_and_real_text_is_not(self):
        self.assertTrue(_looks_garbled(NUDI_TEXT))
        self.assertTrue(_looks_garbled("Notice ���� �� date ���"))
        for text in (
            NOTICE,
            "ಕರ್ನಾಟಕ ಸರ್ಕಾರ - ಆಸ್ತಿ ತೆರಿಗೆ ಬೇಡಿಕೆ ಸೂಚನೆ. ಕೊನೆಯ ದಿನಾಂಕ 15/01/2027.",
            "भारत सरकार आयकर विभाग - सूचना. अंतिम तिथि 15/01/2027 है।",
            "Café José Müller paid Rs. 1,200 at the Bengaluru office on 15/01/2027 for the renewal.",
        ):
            with self.subTest(text=text[:20]):
                self.assertFalse(_looks_garbled(text))


class RenderingTests(FakeGeminiTestCase):
    def test_huge_scanned_pages_are_sent_at_a_bounded_size(self):
        self.extract(build_pdf(("scan", scan_jpeg(size=(2480, 3508)), (2480, 3508))))
        self.assertEqual(max(FakeGemini.calls[0]["size"]), 2000)

    def test_more_than_five_scanned_pages_are_read(self):
        result = self.extract(build_pdf(*[("scan", scan_jpeg())] * 8))
        self.assertEqual(len(FakeGemini.calls), 8)
        self.assertEqual(result.readable_pages, 8)


class PageLimitTests(FakeGeminiTestCase):
    settings_overrides = {"ocr_max_pages": 3}

    def test_pages_beyond_the_limit_are_reported(self):
        result = self.extract(build_pdf(*[("scan", scan_jpeg())] * 5))
        self.assertEqual(len(FakeGemini.calls), 3)
        self.assertTrue(any("first 3 of 5" in w for w in result.warnings))


class OcrServiceFailureTests(FakeGeminiTestCase):
    def test_overloaded_model_is_retried_then_falls_back(self):
        FakeGemini.script = ["503", "503", "ocr"]
        result = self.extract(build_pdf(("scan", scan_jpeg())))
        self.assertTrue(result.is_readable)
        self.assertEqual([c["model"] for c in FakeGemini.calls], ["primary", "primary", "fallback"])

    def test_persistent_outage_is_not_reported_as_an_unreadable_document(self):
        FakeGemini.script = ["503"] * 4
        with self.assertRaises(OcrServiceUnavailable):
            self.extract(build_pdf(("scan", scan_jpeg())))

    def test_blocked_or_empty_answer_moves_to_the_fallback_model(self):
        FakeGemini.script = ["empty", "ocr"]
        self.assertTrue(self.extract(build_pdf(("scan", scan_jpeg()))).is_readable)
        self.assertEqual([c["model"] for c in FakeGemini.calls], ["primary", "fallback"])


class OcrNotConfiguredTests(FakeGeminiTestCase):
    settings_overrides = {"gemini_api_key": ""}

    def test_scanned_pdf_without_ocr_is_a_configuration_error(self):
        with self.assertRaises(OcrNotConfigured):
            self.extract(build_pdf(("scan", scan_jpeg())))

    def test_text_pages_are_still_analysed_without_ocr(self):
        result = self.extract(build_pdf(("text", NOTICE * 2), ("scan", scan_jpeg())))
        self.assertTrue(result.is_readable)
        self.assertTrue(any("no OCR provider" in w for w in result.warnings))


class LlmProviderRetryTests(FakeGeminiTestCase):
    def generate(self):
        return GeminiLlmProvider().generate_text(
            system_instruction="s", user_prompt="u", response_json_schema={"type": "OBJECT"}
        )

    def test_transient_error_is_retried(self):
        FakeGemini.script = ["503", '{"classification": "Government Document"}']
        self.assertEqual(json.loads(self.generate())["classification"], "Government Document")

    def test_truncated_or_empty_answers_become_a_retryable_outage(self):
        FakeGemini.script = ["bad-json", "empty"]
        with self.assertRaises(AiServiceUnavailable):
            self.generate()
        self.assertEqual([c["model"] for c in FakeGemini.calls], ["primary", "fallback"])

    def test_non_transient_errors_fail_immediately(self):
        FakeGemini.script = ["400"]
        with self.assertRaises(RuntimeError) as raised:
            self.generate()
        self.assertNotIsInstance(raised.exception, AiServiceUnavailable)
        self.assertEqual(len(FakeGemini.calls), 1)

    def test_non_object_answers_are_rejected(self):
        with self.assertRaises(AiServiceUnavailable):
            parse_json_object("[1, 2]")


class RejectedApiKeyTests(FakeGeminiTestCase):
    """403 PERMISSION_DENIED: every call fails until an administrator fixes the key."""

    def test_analysis_reports_a_configuration_error_without_retrying(self):
        FakeGemini.script = ["403"]
        with self.assertRaises(LlmConfigurationError) as raised:
            GeminiLlmProvider().generate_text(system_instruction="s", user_prompt="u",
                                              response_json_schema={"type": "OBJECT"})
        self.assertIn("GEMINI_API_KEY", str(raised.exception))
        self.assertEqual(len(FakeGemini.calls), 1)

    def test_scanned_pdf_is_not_reported_as_unreadable(self):
        FakeGemini.script = ["403"]
        with self.assertRaises(LlmConfigurationError):
            self.extract(build_pdf(("scan", scan_jpeg())))

    def test_route_returns_a_503_with_the_reason_code(self):
        app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "email": "a@example.com"}
        self.addCleanup(app.dependency_overrides.clear)
        cases = (
            (LlmConfigurationError("Gemini denied GEMINI_API_KEY.", code="ai_permission_denied"),
             "ai_permission_denied", "GEMINI_API_KEY"),
            (AiServiceUnavailable("quota", code="ai_quota_exceeded"), "ai_quota_exceeded", "quota"),
            (AiServiceUnavailable("overloaded"), "ai_busy", "busy"),
        )
        for error, code, text in cases:
            with self.subTest(code=code):
                with patch("app.routes.documents.analyze_document_pipeline", side_effect=error):
                    response = TestClient(app).post(
                        "/api/documents/analyze",
                        files={"file": ("n.pdf", build_pdf(("text", NOTICE)), "application/pdf")},
                        data={"selected_state": "Karnataka", "language": "English"},
                    )
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["code"], code)
                self.assertIn(text, response.json()["error"])


class ProviderErrorKindTests(FakeGeminiTestCase):
    """Each provider failure maps to its own code, so the user sees the real reason."""

    def generate(self):
        return GeminiLlmProvider().generate_text(
            system_instruction="s", user_prompt="u", response_json_schema={"type": "OBJECT"}
        )

    def assert_setup_error(self, script, code):
        FakeGemini.script = list(script)
        with self.assertRaises(LlmConfigurationError) as raised:
            self.generate()
        self.assertEqual(raised.exception.code, code)
        return raised.exception

    def test_invalid_key_and_permission_denied_are_told_apart(self):
        self.assertEqual(self.assert_setup_error(["403"], "ai_permission_denied").code,
                         "ai_permission_denied")
        error = self.assert_setup_error(["bad-key"], "ai_key_invalid")
        self.assertNotIn("AIzaSyFAKE", str(error))  # key-like text never reaches messages or logs

    def test_unavailable_model_falls_back_then_reports_the_model(self):
        FakeGemini.script = ["404", '{"ok": true}']
        self.assertEqual(json.loads(self.generate()), {"ok": True})
        self.assertEqual([c["model"] for c in FakeGemini.calls], ["primary", "fallback"])
        FakeGemini.calls = []
        error = self.assert_setup_error(["404", "404"], "ai_model_unavailable")
        self.assertIn("fallback", str(error))

    def test_quota_is_retried_then_reported_as_quota(self):
        FakeGemini.script = ["429"] * 4
        with self.assertRaises(AiServiceUnavailable) as raised:
            self.generate()
        self.assertEqual(raised.exception.code, "ai_quota_exceeded")

    def test_quota_during_ocr_keeps_its_code(self):
        FakeGemini.script = ["429"] * 4
        with self.assertRaises(OcrServiceUnavailable) as raised:
            self.extract(build_pdf(("scan", scan_jpeg())))
        self.assertEqual(raised.exception.code, "ai_quota_exceeded")


class EnvFilePrecedenceTests(unittest.TestCase):
    """A stale OS-level GEMINI_API_KEY must not replace the key in backend/.env."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.env_file = Path(tmp.name) / ".env"
        self.env_file.write_text("GEMINI_API_KEY=key-from-dotenv\nJWT_SECRET=test-secret\n", encoding="utf-8")

    def test_dotenv_value_wins_and_the_override_is_reported(self):
        with patch.dict(os.environ, {"GEMINI_API_KEY": "stale-key-from-os"}), \
             patch("app.config.ENV_FILE", self.env_file):
            self.assertEqual(Settings(_env_file=self.env_file).gemini_api_key, "key-from-dotenv")
            self.assertEqual(env_overrides_ignored(), ["GEMINI_API_KEY"])

    def test_os_environment_still_configures_hosts_without_a_dotenv_entry(self):
        with patch.dict(os.environ, {"GEMINI_MODEL": "model-from-os"}):
            self.assertEqual(Settings(_env_file=self.env_file).gemini_model, "model-from-os")


class AnalyzeRouteTests(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "email": "a@example.com"}
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def post(self, data, content_type, **form):
        return self.client.post(
            "/api/documents/analyze",
            files={"file": ("notice.pdf", data, content_type)},
            data={"selected_state": "Karnataka", "language": "English", **form},
        )

    def test_file_type_comes_from_the_content_not_the_browser_label(self):
        pdf = build_pdf(("text", NOTICE))
        with patch("app.routes.documents.extract_and_validate_document",
                   side_effect=DocumentRejected("pdf_damaged", "stop here")) as extract:
            for label in ("application/octet-stream", "", "image/jpeg"):
                with self.subTest(label=label):
                    self.post(pdf, label or "application/octet-stream")
                    self.assertEqual(extract.call_args.args[1], "application/pdf")
            self.post(scan_jpeg(), "application/pdf")
            self.assertEqual(extract.call_args.args[1], "image/jpeg")
        response = self.post(b"just some text, not a document", "application/pdf")
        self.assertEqual(response.status_code, 400)
        self.assertIn("Invalid file type", response.json()["error"])

    def test_password_is_passed_through_and_errors_carry_a_code(self):
        with patch("app.routes.documents.extract_and_validate_document",
                   side_effect=DocumentRejected("pdf_password_incorrect", "wrong password")) as extract:
            response = self.post(build_pdf(("text", NOTICE)), "application/pdf", pdf_password="ASHA1990")
        self.assertEqual(extract.call_args.kwargs["password"], "ASHA1990")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["code"], "pdf_password_incorrect")
        self.assertEqual(response.json()["error"], "wrong password")

    def test_ai_outage_is_a_retryable_503_not_a_500(self):
        for target in ("extract_and_validate_document", "analyze_document_pipeline"):
            with self.subTest(stage=target):
                with patch("app.routes.documents.extract_and_validate_document"), \
                     patch(f"app.routes.documents.{target}", side_effect=AiServiceUnavailable("busy")):
                    response = self.post(build_pdf(("text", NOTICE)), "application/pdf")
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["code"], "ai_busy")


if __name__ == "__main__":
    unittest.main()
