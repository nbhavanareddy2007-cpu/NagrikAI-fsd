"""Voice generation across several Gemini keys and voice models (GEMINI_TTS_API_KEYS):
quota memory per key and model, rejected keys never reused, keys never logged."""

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from google.genai import errors

from app.services import ai_service
from app.services.llm_provider import AiServiceUnavailable, LlmConfigurationError, quota_scope

KEYS = ("test-voice-key-one-not-real", "test-voice-key-two-not-real",
        "test-voice-key-three-not-real")
MODELS = ("gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts")


def api_error(code, status, message, quota_id=None, retry="37s"):
    details = []
    if quota_id:
        details = [
            {"@type": "type.googleapis.com/google.rpc.QuotaFailure",
             "violations": [{"quotaMetric": "generativelanguage.googleapis.com/generate_content_free_tier_requests",
                             "quotaId": quota_id}]},
            {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": retry},
        ]
    body = {"error": {"code": code, "status": status, "message": message, "details": details}}
    return (errors.ServerError if code >= 500 else errors.ClientError)(code, body)


def daily_quota():
    return api_error(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota.",
                     "GenerateRequestsPerDayPerProjectPerModel-FreeTier")


def minute_quota():
    return api_error(429, "RESOURCE_EXHAUSTED", "You exceeded your current quota. Please retry in 21s.",
                     "GenerateRequestsPerMinutePerProjectPerModel-FreeTier", retry="21s")


def overloaded():
    return api_error(503, "UNAVAILABLE", "This model is currently experiencing high demand.")


def invalid_key():
    return api_error(400, "INVALID_ARGUMENT", "API key not valid. Please pass a valid API key.")


def no_permission():
    return api_error(403, "PERMISSION_DENIED", "The caller does not have permission.")


def audio_reply():
    inline = SimpleNamespace(data=bytes(4800), mime_type="audio/L16;codec=pcm;rate=24000")
    part = SimpleNamespace(inline_data=inline)
    return SimpleNamespace(candidates=[SimpleNamespace(content=SimpleNamespace(parts=[part]))])


class FakeGemini:
    """genai.Client stand-in: each (key, model) plays its own script; default is audio."""

    def __init__(self):
        self.scripts = {}
        self.calls = []

    def script(self, key, model, *actions):
        self.scripts[(key, model)] = list(actions)

    def client(self, api_key=None, **_kwargs):
        fake = self

        class Models:
            def generate_content(self, model, contents, config=None):
                fake.calls.append((api_key, model))
                actions = fake.scripts.get((api_key, model)) or []
                action = actions.pop(0) if actions else "audio"
                if isinstance(action, Exception):
                    raise action
                return audio_reply()

        return SimpleNamespace(models=Models())


class QuotaScopeTests(unittest.TestCase):
    def test_daily_and_per_minute_limits_are_told_apart(self):
        scope, seconds = quota_scope(daily_quota())
        self.assertEqual(scope, "daily")
        self.assertGreater(seconds, 60)  # until midnight Pacific, not the 37s hint
        self.assertEqual(quota_scope(minute_quota()), ("short", 21.0))
        self.assertIsNone(quota_scope(overloaded()))
        self.assertIsNone(quota_scope(invalid_key()))


class MultipleVoiceKeyTests(unittest.TestCase):
    def setUp(self):
        ai_service.voice_quota.clear()
        self.addCleanup(ai_service.voice_quota.clear)
        self.gemini = FakeGemini()
        self.settings = SimpleNamespace(
            tts_provider="gemini_tts", gemini_api_key=KEYS[0], gemini_tts_model=MODELS[0],
            gemini_tts_fallback_models=MODELS[1],
            gemini_tts_api_keys=f" {KEYS[1]} ,{KEYS[2]},{KEYS[0]},",
        )
        for p in (patch("google.genai.Client", self.gemini.client),
                  patch.object(ai_service, "get_settings", return_value=self.settings)):
            p.start()
            self.addCleanup(p.stop)

    def speak(self):
        return ai_service.generate_server_speech_audio("ಆಸ್ತಿ ತೆರಿಗೆ ಪಾವತಿಸಿ.", "Kannada")

    def exhaust(self, key, error=daily_quota):
        for model in MODELS:
            self.gemini.script(key, model, error())

    def test_keys_come_in_order_without_duplicates_or_blanks(self):
        self.assertEqual(ai_service._tts_api_keys(self.settings), list(KEYS))
        self.settings.gemini_tts_api_keys = ""
        self.assertEqual(ai_service._tts_api_keys(self.settings), [KEYS[0]])

    def test_first_key_used_while_it_has_quota(self):
        self.assertEqual(self.speak()["mimeType"], "audio/wav")
        self.assertEqual(self.gemini.calls, [(KEYS[0], MODELS[0])])

    def test_daily_quota_moves_to_the_next_model_then_the_next_key(self):
        self.exhaust(KEYS[0])
        self.assertEqual(self.speak()["mimeType"], "audio/wav")
        self.assertEqual(self.gemini.calls, [(KEYS[0], MODELS[0]), (KEYS[0], MODELS[1]), (KEYS[1], MODELS[0])])

    def test_exhausted_daily_quota_is_not_called_again(self):
        self.exhaust(KEYS[0])
        self.speak()
        self.gemini.calls.clear()
        for _ in range(3):
            self.speak()
        self.assertEqual(self.gemini.calls, [(KEYS[1], MODELS[0])] * 3)

    def test_quota_is_remembered_per_key_and_model(self):
        self.gemini.script(KEYS[0], MODELS[0], daily_quota())
        self.speak()
        self.gemini.calls.clear()
        self.speak()
        self.assertEqual(self.gemini.calls, [(KEYS[0], MODELS[1])])  # key 1's other model still used

    def test_per_minute_limit_rests_only_briefly(self):
        self.gemini.script(KEYS[0], MODELS[0], minute_quota())
        with patch("app.services.llm_provider.time.monotonic", return_value=1000.0):
            self.speak()
        self.gemini.calls.clear()
        with patch("app.services.llm_provider.time.monotonic", return_value=1000.0 + 22):
            self.speak()
        self.assertEqual(self.gemini.calls, [(KEYS[0], MODELS[0])])  # 21s later it is used again

    def test_overloaded_model_tries_the_next_option_without_waiting(self):
        self.gemini.script(KEYS[0], MODELS[0], overloaded())
        with patch("app.services.llm_provider.time.sleep") as sleep:
            self.assertEqual(self.speak()["mimeType"], "audio/wav")
        sleep.assert_not_called()
        self.assertEqual(self.gemini.calls, [(KEYS[0], MODELS[0]), (KEYS[0], MODELS[1])])

    def test_invalid_or_unauthorized_key_is_never_used_again_and_never_logged(self):
        self.gemini.script(KEYS[0], MODELS[0], invalid_key())
        self.gemini.script(KEYS[1], MODELS[0], no_permission())
        with self.assertLogs("nagrikai", level="WARNING") as logs:
            self.assertEqual(self.speak()["mimeType"], "audio/wav")
        self.assertEqual(self.gemini.calls, [(KEYS[0], MODELS[0]), (KEYS[1], MODELS[0]), (KEYS[2], MODELS[0])])
        for key in KEYS:
            self.assertNotIn(key, "".join(logs.output))
        self.gemini.calls.clear()
        self.speak()
        self.assertEqual(self.gemini.calls, [(KEYS[2], MODELS[0])])

    def test_every_option_exhausted_reports_quota_and_stops_calling(self):
        for key in KEYS:
            self.exhaust(key)
        with self.assertRaises(AiServiceUnavailable) as raised:
            self.speak()
        self.assertEqual(raised.exception.code, "ai_quota_exceeded")  # frontend: browser voice
        self.assertEqual(len(self.gemini.calls), len(KEYS) * len(MODELS))  # each once
        for key in KEYS:
            self.assertNotIn(key, str(raised.exception))
        self.gemini.calls.clear()
        with self.assertRaises(AiServiceUnavailable):
            self.speak()
        self.assertEqual(self.gemini.calls, [])

    def test_shared_project_keys_cost_one_call_each_then_rest(self):
        # Two keys from one Google Cloud project share its quota: the second key's
        # first call gets the same daily 429 and that key rests too. No loop.
        self.settings.gemini_tts_api_keys = KEYS[1]
        self.exhaust(KEYS[0])
        self.exhaust(KEYS[1])
        with self.assertLogs("nagrikai", level="WARNING") as logs, self.assertRaises(AiServiceUnavailable):
            self.speak()
        self.assertEqual(len(self.gemini.calls), 4)
        self.assertIn("same Google Cloud project", "".join(logs.output))

    def test_overload_somewhere_and_quota_elsewhere_reports_busy(self):
        self.exhaust(KEYS[0], overloaded)
        self.exhaust(KEYS[1])
        self.exhaust(KEYS[2])
        with self.assertRaises(AiServiceUnavailable) as raised:
            self.speak()
        self.assertEqual(raised.exception.code, "ai_busy")

    def test_all_keys_rejected_is_a_setup_error(self):
        for key in KEYS:
            self.gemini.script(key, MODELS[0], invalid_key())
        with self.assertRaises(LlmConfigurationError) as raised:
            self.speak()
        self.assertEqual(raised.exception.code, "ai_key_invalid")



class VoiceKeyConfigurationTests(unittest.TestCase):
    """GEMINI_TTS_API_KEYS as people type it into the Render dashboard."""

    def keys(self, extra, main="main-key-not-real"):
        return ai_service._tts_api_keys(SimpleNamespace(gemini_api_key=main, gemini_tts_api_keys=extra))

    def test_separators_quotes_and_pasted_name_are_tolerated(self):
        for typed in ("k2,k3", " k2 , k3 ", "k2;k3", "k2 k3", "k2\nk3", '"k2,k3"', "'k2', 'k3'",
                      "GEMINI_TTS_API_KEYS=k2,k3"):
            with self.subTest(typed=typed):
                self.assertEqual(self.keys(typed), ["main-key-not-real", "k2", "k3"])

    def test_same_key_as_gemini_api_key_adds_nothing(self):
        self.assertEqual(self.keys("main-key-not-real"), ["main-key-not-real"])
        self.assertEqual(self.keys(""), ["main-key-not-real"])

    def test_status_reports_only_a_count(self):
        from fastapi.testclient import TestClient
        from app.main import app
        settings = SimpleNamespace(
            tts_provider="gemini_tts", gemini_api_key=KEYS[0], gemini_tts_api_keys=",".join(KEYS[1:]),
            gemini_tts_model=MODELS[0], gemini_tts_fallback_models=MODELS[1])
        with patch.object(ai_service, "get_settings", return_value=settings):
            body = TestClient(app).get("/api/system/status").text
        self.assertIn('"ttsKeyCount":3', body.replace(" ", ""))
        for key in KEYS:
            self.assertNotIn(key, body)


class VoiceAttemptLogTests(MultipleVoiceKeyTests.__mro__[0]):
    def test_logs_name_the_key_index_model_and_reason_but_never_the_key(self):
        self.exhaust(KEYS[0])
        with self.assertLogs("nagrikai", level="INFO") as logs:
            self.speak()
        text = "\n".join(logs.output)
        self.assertIn("trying voice key 1/3", text)
        self.assertIn("Voice quota (daily) used up for voice key 1/3", text)
        self.assertIn("trying voice key 2/3", text)
        for key in KEYS:
            self.assertNotIn(key, text)

    def test_summary_log_when_everything_fails(self):
        for key in KEYS:
            self.exhaust(key)
        with self.assertLogs("nagrikai", level="WARNING") as logs, self.assertRaises(AiServiceUnavailable):
            self.speak()
        self.assertIn("all 3 key(s) failed; the browser voice takes over", "\n".join(logs.output))


if __name__ == "__main__":
    unittest.main()
