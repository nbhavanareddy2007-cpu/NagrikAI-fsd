"""Regression tests for server-side voice (Gemini TTS)."""

import base64
import io
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.main import app
from app.services import ai_service
from app.services.llm_provider import AiServiceUnavailable, LlmConfigurationError
from app.services.security import get_current_user


def settings(**overrides):
    values = dict(tts_provider="gemini_tts", gemini_api_key="test-key",
                  gemini_tts_model="gemini-2.5-flash-preview-tts",
                  gemini_tts_fallback_models="gemini-3.8-flash-lite-tts,gemini-3.8-flash-tts")
    values.update(overrides)
    return SimpleNamespace(**values)


def audio_reply(seconds=1):
    pcm = b"\x00\x00" * 24000 * seconds
    inline = SimpleNamespace(data=pcm, mime_type="audio/L16;codec=pcm;rate=24000")
    return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[SimpleNamespace(inline_data=inline)]))])


EMPTY = SimpleNamespace(candidates=[])


class FakeTts:
    calls = []
    script = []

    def __init__(self, *args, **kwargs):
        self.models = self

    def generate_content(self, model, contents, config=None):
        FakeTts.calls.append((model, contents))
        action = FakeTts.script.pop(0) if FakeTts.script else "audio"
        if isinstance(action, Exception):
            raise action
        return EMPTY if action == "empty" else audio_reply()


class VoiceGenerationTests(unittest.TestCase):
    def speak(self, text="ಆಸ್ತಿ ತೆರಿಗೆ ಪಾವತಿಸಿ.", language="Kannada", **overrides):
        with patch("google.genai.Client", FakeTts), \
             patch.object(ai_service, "get_settings", return_value=settings(**overrides)):
            return ai_service.generate_server_speech_audio(text, language)

    def setUp(self):
        FakeTts.calls, FakeTts.script = [], []
        ai_service.voice_quota.clear()  # quota memory must not leak between tests
        self.addCleanup(ai_service.voice_quota.clear)

    def test_audio_is_playable_wav_with_its_duration(self):
        out = self.speak()
        wav = base64.b64decode(out["audioBase64"])
        self.assertEqual((out["mimeType"], wav[:4], out["durationSeconds"]), ("audio/wav", b"RIFF", 1.0))
        with wave.open(io.BytesIO(wav)) as audio:
            self.assertEqual(audio.getframerate(), 24000)
        self.assertIn("in Kannada", FakeTts.calls[0][1])  # language instruction sent with the text

    def test_quota_on_the_configured_model_falls_back_to_the_next_voice_model(self):
        FakeTts.script = [RuntimeError("429 RESOURCE_EXHAUSTED. You exceeded your current quota.")]
        self.speak()
        self.assertEqual([m for m, _ in FakeTts.calls], ["gemini-2.5-flash-preview-tts", "gemini-3.8-flash-lite-tts"])

    def test_all_models_over_quota_is_reported_as_quota(self):
        FakeTts.script = [RuntimeError("429 RESOURCE_EXHAUSTED")] * 3
        with self.assertRaises(AiServiceUnavailable) as raised:
            self.speak()
        self.assertEqual(raised.exception.code, "ai_quota_exceeded")

    def test_a_reply_without_audio_is_retried_then_falls_back(self):
        FakeTts.script = ["empty", "empty", "audio"]
        self.assertEqual(self.speak()["mimeType"], "audio/wav")
        self.assertEqual(len(FakeTts.calls), 3)

    def test_rejected_key_is_a_setup_error_not_retried(self):
        FakeTts.script = [RuntimeError("403 PERMISSION_DENIED")]
        with self.assertRaises(LlmConfigurationError) as raised:
            self.speak()
        self.assertEqual(raised.exception.code, "ai_permission_denied")
        self.assertEqual(len(FakeTts.calls), 1)

    def test_text_longer_than_one_minute_of_audio_is_refused_not_cut_off(self):
        with self.assertRaises(ValueError):
            self.speak("ಪದ " * 400)
        self.assertEqual(FakeTts.calls, [])


class VoiceRouteTests(unittest.TestCase):
    def setUp(self):
        app.dependency_overrides[get_current_user] = lambda: {"id": "u1", "email": "a@example.com"}
        self.addCleanup(app.dependency_overrides.clear)
        self.client = TestClient(app)

    def post(self, error, language="Tamil"):
        with patch("app.routes.tts.generate_server_speech_audio", side_effect=error):
            return self.client.post("/api/tts/speak", json={"text": "சொத்து வரி", "language": language})

    def test_errors_carry_a_code_the_voice_panel_can_explain(self):
        cases = [
            (NotImplementedError("disabled"), 501, "tts_disabled"),
            (ValueError("too long"), 400, "tts_text_too_long"),
            (AiServiceUnavailable("quota", code="ai_quota_exceeded"), 503, "ai_quota_exceeded"),
            (LlmConfigurationError("bad key", code="ai_key_invalid"), 503, "ai_key_invalid"),
            (RuntimeError("boom"), 500, "tts_failed"),
        ]
        for error, status, code in cases:
            with self.subTest(code=code):
                response = self.post(error)
                self.assertEqual((response.status_code, response.json()["code"]), (status, code))

    def test_an_unknown_language_is_refused_instead_of_read_in_english(self):
        response = self.post(None, language="Hindi")
        self.assertEqual((response.status_code, response.json()["code"]), (400, "tts_language_unsupported"))


if __name__ == "__main__":
    unittest.main()
