"""Regression tests for multilingual explanations (one class per bug)."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from app.routes.documents import _translated_view
from app.services import ai_service, translation_service
from app.services.llm_provider import AiServiceUnavailable, gemini_models
from app.services.ocr_service import OcrExtractionResult
from app.utils.language_check import is_in_language, language_problems, script_share

KANNADA = "ಆಸ್ತಿ ತೆರಿಗೆ ಪಾವತಿಸಲು ಕೊನೆಯ ದಿನಾಂಕ ಹತ್ತಿರವಾಗಿದೆ, ದಯವಿಟ್ಟು ಸಮಯಕ್ಕೆ ಪಾವತಿಸಿ."
ENGLISH = "The property tax must be paid before the last date to avoid a penalty."
DOC = ("Property Tax Demand Notice. The last date for payment is 15/01/2027. "
       "Pay by 15/01/2027 to avoid a penalty. Pay online at bbmptax.karnataka.gov.in.")


def detailed_answer(prose, context="The last date for payment is 15/01/2027.", action="Pay by 15/01/2027"):
    return json.dumps({
        "summary": prose, "purpose": prose, "why_received": prose, "what_it_means": prose,
        "required_actions": [prose], "checklist": [prose], "important_details": [],
        "important_dates": [{
            "label": "Last date", "original_date_text": "15/01/2027", "date_type": "payment_deadline",
            "surrounding_context": context, "associated_action": action,
            "is_actionable_deadline": True, "confidence": "high", "explanation": prose}],
        "official_sources_text": [], "related_schemes_text": [], "uncertainties": [],
    })


class ScriptedLlm:
    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    def generate_text(self, **kwargs):
        self.calls.append(kwargs)
        return self.answers.pop(0)


def run_stage6(llm, language, insist=False):
    ocr = OcrExtractionResult(extracted_text=DOC, ocr_quality="high", confidence_score=94, page_count=1,
                              readable_pages=1, source_method="pymupdf_pdf_text", is_readable=True)
    return ai_service._run_stage6_detailed_analysis(
        llm=llm, extracted_text=DOC,
        classification={"classification": "Government Document", "document_type": "Notice",
                        "document_category": "Tax", "issuing_authority": "BBMP", "issuing_department": "Revenue"},
        ocr=ocr, ocr_confidence_note="", selected_state="Karnataka", detected_state="Karnataka",
        language=language, matched_sources=[], official_source_note="", matched_schemes=[],
        insist_on_language=insist)


class LanguageCheckTests(unittest.TestCase):
    def test_script_share_ignores_urls_codes_and_short_texts(self):
        self.assertGreater(script_share(KANNADA + " bbmptax.karnataka.gov.in BBMP/RV/2026", "Kannada"), 0.9)
        self.assertEqual(script_share(ENGLISH, "Kannada"), 0.0)
        self.assertIsNone(script_share("BBMP 14,250", "Tamil"))

    def test_english_prose_under_a_kannada_label_is_detected(self):
        analysis = {"summary": ENGLISH, "what_it_means": KANNADA}
        self.assertEqual(language_problems(analysis, "Kannada"), ["summary"])
        self.assertTrue(is_in_language(KANNADA, "Kannada"))


class FallbackModelTests(unittest.TestCase):
    def test_an_overloaded_model_has_other_models_to_fall_back_to(self):
        settings = SimpleNamespace(gemini_model="gemini-3.5-flash-lite", gemini_fallback_model="gemini-3.5-flash-lite",
                                   gemini_extra_fallback_models="gemini-3.1-flash-lite, gemini-3.5-flash")
        with patch("app.services.llm_provider.get_settings", return_value=settings):
            self.assertEqual(gemini_models(),
                             ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-3.5-flash"])


class AnalysisLanguageTests(unittest.TestCase):
    def pipeline(self, llm, language):
        ocr = OcrExtractionResult(extracted_text=DOC, ocr_quality="high", confidence_score=94, page_count=1,
                                  readable_pages=1, source_method="pymupdf_pdf_text", is_readable=True)
        stage3 = {"classification": "Government Document", "document_type": "Notice", "document_category": "Tax",
                  "issuing_authority": "BBMP", "issuing_department": "Revenue", "detected_state": "Karnataka",
                  "is_central_government": False, "confidence": "high", "classification_reason": "",
                  "short_message_localized": ""}
        with patch.object(ai_service, "get_llm_provider", return_value=llm), \
             patch.object(ai_service, "_run_stage3_classification", return_value=stage3):
            return ai_service.analyze_document_pipeline(ocr=ocr, selected_state="Karnataka", language=language)

    def test_english_answer_for_kannada_is_retried_with_a_stricter_instruction(self):
        llm = ScriptedLlm(detailed_answer(ENGLISH), detailed_answer(KANNADA))
        result = self.pipeline(llm, "Kannada")
        self.assertEqual(result["summary"], KANNADA)
        self.assertEqual(len(llm.calls), 2)
        self.assertIn("not written in Kannada", llm.calls[1]["system_instruction"])

    def test_persistent_wrong_language_is_an_error_not_an_english_result(self):
        llm = ScriptedLlm(detailed_answer(ENGLISH), detailed_answer(ENGLISH))
        with self.assertRaises(AiServiceUnavailable) as raised:
            self.pipeline(llm, "Tamil")
        self.assertEqual(raised.exception.code, "ai_language_failed")

    def test_english_still_works_in_one_call(self):
        llm = ScriptedLlm(detailed_answer(ENGLISH))
        self.assertEqual(self.pipeline(llm, "English")["summary"], ENGLISH)
        self.assertEqual(len(llm.calls), 1)


class DeadlineContextTests(unittest.TestCase):
    def test_deadline_survives_a_context_quote_that_misses_the_action_sentence(self):
        # Seen from Gemini in Tamil: the action is in the sentence after the quoted one.
        result = run_stage6(ScriptedLlm(detailed_answer(KANNADA)), "Kannada")
        (date,) = result["important_dates"]
        self.assertTrue(date["is_actionable_deadline"])
        self.assertEqual(date["date_type"], "payment_deadline")
        self.assertIn("Pay by 15/01/2027", date["surrounding_context"])

    def test_an_action_not_in_the_document_is_still_rejected(self):
        answer = detailed_answer(KANNADA, action="Pay the late fee")
        (date,) = run_stage6(ScriptedLlm(answer), "Kannada")["important_dates"]
        self.assertFalse(date["is_actionable_deadline"])


class TranslationLanguageTests(unittest.TestCase):
    source = {"language": "English", "summary": ENGLISH, "why_received": ENGLISH, "what_it_means": ENGLISH,
              "required_actions": [ENGLISH], "important_dates": [], "official_source_matches": []}

    def translated(self, prose):
        return json.dumps({"summary": prose, "why_received": prose, "what_it_means": prose,
                           "required_actions": [prose]})

    def translate(self, *answers):
        llm = ScriptedLlm(*answers)
        settings = SimpleNamespace(translation_provider="llm", google_translate_api_key="")
        with patch.object(translation_service, "get_llm_provider", return_value=llm), \
             patch.object(translation_service, "get_settings", return_value=settings):
            return translation_service.translate_stored_analysis(self.source, "Malayalam"), llm

    def test_untranslated_answer_is_retried_then_refused(self):
        malayalam = "വസ്തു നികുതി അവസാന തീയതിക്ക് മുമ്പ് അടയ്ക്കണം, അല്ലെങ്കിൽ പിഴ ലഭിക്കും."
        result, llm = self.translate(self.translated(ENGLISH), self.translated(malayalam))
        self.assertEqual(result["summary"], malayalam)
        self.assertEqual(len(llm.calls), 2)
        with self.assertRaises(AiServiceUnavailable) as raised:
            self.translate(self.translated(ENGLISH), self.translated(ENGLISH))
        self.assertEqual(raised.exception.code, "ai_language_failed")

    def test_a_bad_cached_translation_is_not_served(self):
        record = {"analysis_id": "a1", "language": "English", "summary": ENGLISH,
                  "translations": {"Kannada": {"language": "Kannada", "summary": ENGLISH}}}
        with patch("app.routes.documents.translate_stored_analysis",
                   return_value={"language": "Kannada", "summary": KANNADA}) as translate:
            self.assertEqual(_translated_view(record, "Kannada")["summary"], KANNADA)
        translate.assert_called_once()


class ServerVoiceTests(unittest.TestCase):
    def test_gemini_pcm_audio_is_wrapped_as_playable_wav(self):
        import io
        import wave

        wav = ai_service._pcm_to_wav(b"\x00\x01" * 24000, "audio/L16;codec=pcm;rate=24000")
        self.assertEqual(wav[:4], b"RIFF")
        with wave.open(io.BytesIO(wav)) as audio:
            self.assertEqual((audio.getframerate(), audio.getnchannels(), audio.getnframes()), (24000, 1, 24000))


if __name__ == "__main__":
    unittest.main()
