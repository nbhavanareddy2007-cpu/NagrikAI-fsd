from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Protocol, Tuple
from zoneinfo import ZoneInfo

from app.config import get_settings

logger = logging.getLogger("nagrikai.llm")

# Upper bound for one AI call, so a hung provider can't hold a request forever.
AI_TIMEOUT_SECONDS = get_settings().ai_timeout_seconds

# Errors worth retrying: overload, rate limits, server faults and timeouts.
_TRANSIENT_ERROR_RE = re.compile(
    r"\b(?:429|500|502|503|504)\b|UNAVAILABLE|RESOURCE_EXHAUSTED|INTERNAL|DEADLINE_EXCEEDED|"
    r"high demand|overloaded|try again later|temporar|timed? ?out|timeout|"
    r"connection (?:reset|aborted|error)|remote ?protocol",
    re.IGNORECASE,
)
_TIMEOUT_RE = re.compile(r"timed? ?out|timeout|DEADLINE_EXCEEDED", re.IGNORECASE)
# Errors an administrator must fix; retrying cannot help. Checked in this order.
_KEY_INVALID_RE = re.compile(
    r"API_KEY_INVALID|API key not valid|API key expired|UNAUTHENTICATED|\b401\b|"
    r"AuthenticationError|Incorrect API key|invalid[_ ]api[_ ]key",
    re.IGNORECASE,
)
_PERMISSION_RE = re.compile(
    r"PERMISSION_DENIED|\b403\b|reported as leaked|PermissionDeniedError", re.IGNORECASE
)
_MODEL_UNAVAILABLE_RE = re.compile(
    r"\b404\b|NOT_FOUND|no longer available|model_not_found|NotFoundError|"
    r"not supported for generateContent",
    re.IGNORECASE,
)
# Quota or rate limit: may pass after a while, but deserves its own message.
_QUOTA_RE = re.compile(r"\b429\b|RESOURCE_EXHAUSTED|quota|rate.?limit|RateLimitError", re.IGNORECASE)
_KEY_LIKE_RE = re.compile(r"AIza[0-9A-Za-z_\-]{20,}|sk-[0-9A-Za-z_\-]{16,}")
_RETRY_BACKOFF_SECONDS = 2.0
# A daily limit ("...PerDay..." quota id) resets at midnight Pacific time; any other 429
# is a per-minute limit that Gemini says how long to wait for ("retryDelay": "37s").
_DAILY_QUOTA_RE = re.compile(r"PerDay|per day|daily", re.IGNORECASE)
_RETRY_DELAY_RE = re.compile(r"retry ?Delay'?\"?:? ?'?\"?([0-9.]+)s|retry in ([0-9.]+) ?s", re.IGNORECASE)
_QUOTA_RESET_TZ = ZoneInfo("America/Los_Angeles")
_SHORT_QUOTA_REST_SECONDS = 60.0


class LlmConfigurationError(RuntimeError):
    """The AI provider cannot be used until an administrator fixes its setup: missing,
    invalid or rejected key, or an unavailable model. `code` names which."""

    def __init__(self, message: str, code: str = "ai_not_configured") -> None:
        super().__init__(message)
        self.code = code


class AiServiceUnavailable(RuntimeError):
    """The AI provider was busy, over quota, blocked or returned nothing usable after
    retries. Unlike an unreadable document, trying again later can succeed."""

    def __init__(self, message: str, code: str = "ai_busy") -> None:
        super().__init__(message)
        self.code = code


class LlmProvider(Protocol):
    provider_name: str

    def generate_text(
        self,
        *,
        system_instruction: str,
        user_prompt: str,
        response_json_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        ...


def is_transient_error(exc: BaseException) -> bool:
    return bool(_TRANSIENT_ERROR_RE.search(f"{type(exc).__name__}: {exc}"))


def sanitize_error(exc: BaseException) -> str:
    """Short provider error text for logs and messages, with anything key-like removed."""
    text = str(getattr(exc, "message", None) or exc)
    text = text.split("{'error'", 1)[0].strip() or text  # drop the raw JSON body
    return _KEY_LIKE_RE.sub("<redacted-key>", text).strip()[:300]


def _status(exc: BaseException) -> str:
    code = getattr(exc, "code", None) or getattr(exc, "status_code", None)
    status = getattr(exc, "status", None)
    parts = [str(p) for p in (code, status) if p and not callable(p)]
    return " ".join(parts) or type(exc).__name__


def setup_error(
    provider: str, key_name: str, model: str, exc: BaseException
) -> Optional[LlmConfigurationError]:
    """The configuration error behind a provider failure, or None if it is not one."""
    detail = f"{type(exc).__name__}: {exc}"
    reason = f"{_status(exc)}: {sanitize_error(exc)}"
    if _KEY_INVALID_RE.search(detail):
        return LlmConfigurationError(
            f"{provider} says {key_name} is invalid or expired ({reason}). Put a valid key "
            f"in backend/.env and restart the backend.",
            code="ai_key_invalid",
        )
    if _PERMISSION_RE.search(detail):
        return LlmConfigurationError(
            f"{provider} denied permission to {key_name} ({reason}). The key's project "
            "must have the API enabled and the key must be allowed to call it.",
            code="ai_permission_denied",
        )
    if _MODEL_UNAVAILABLE_RE.search(detail):
        return LlmConfigurationError(
            f"{provider} model '{model}' is not available to this key ({reason}). "
            "Set a model the key can use in backend/.env and restart the backend.",
            code="ai_model_unavailable",
        )
    return None


def quota_scope(exc: BaseException) -> Optional[Tuple[str, float]]:
    """For a quota error (429 / RESOURCE_EXHAUSTED): ("daily" | "short", seconds to rest).
    None for any other error."""
    detail = f"{_status(exc)} {exc}"
    if not re.search(r"\b429\b|RESOURCE_EXHAUSTED", detail):
        return None
    if _DAILY_QUOTA_RE.search(detail):
        now = datetime.now(_QUOTA_RESET_TZ)
        reset = (now + timedelta(days=1)).replace(hour=0, minute=0, second=5, microsecond=0)
        return "daily", max(60.0, (reset - now).total_seconds())
    match = _RETRY_DELAY_RE.search(detail)
    delay = float(next(g for g in match.groups() if g)) if match else _SHORT_QUOTA_REST_SECONDS
    return "short", min(max(delay, 1.0), 300.0)


def key_fingerprint(api_key: str) -> str:
    """A short, non-reversible name for an API key: safe in logs and bookkeeping."""
    return "key-" + hashlib.sha256(api_key.encode("utf-8")).hexdigest()[:8]


class QuotaBook:
    """Remembers which (key, model) pairs are over quota, and which keys Gemini rejected,
    so an exhausted quota or a bad key is not called again on every request."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._resting: Dict[Tuple[str, str], Tuple[float, str]] = {}
        self._rejected: Dict[str, str] = {}

    def rest(self, key_id: str, model: str, scope: str, seconds: float) -> None:
        with self._lock:
            self._resting[(key_id, model)] = (time.monotonic() + seconds, scope)

    def resting(self, key_id: str, model: str) -> Optional[str]:
        with self._lock:
            entry = self._resting.get((key_id, model))
            if entry and entry[0] > time.monotonic():
                return entry[1]
            self._resting.pop((key_id, model), None)
            return None

    def reject(self, key_id: str, code: str) -> None:
        """A key Gemini called invalid or unauthorized: never used again until restart
        (changing a key's value on Render restarts the service)."""
        with self._lock:
            self._rejected[key_id] = code

    def rejected(self, key_id: str) -> Optional[str]:
        with self._lock:
            return self._rejected.get(key_id)

    def clear(self) -> None:
        with self._lock:
            self._resting.clear()
            self._rejected.clear()


def is_auth_error(exc: BaseException) -> bool:
    detail = f"{type(exc).__name__}: {exc}"
    return bool(_KEY_INVALID_RE.search(detail) or _PERMISSION_RE.search(detail))


def _extract_json_block(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


def parse_json_object(raw: str) -> Dict[str, Any]:
    """A provider answer requested as a JSON object; anything else is a failed answer."""
    try:
        parsed = json.loads(raw or "{}")
    except ValueError as exc:
        raise AiServiceUnavailable("The AI service returned an unreadable answer.") from exc
    if not isinstance(parsed, dict):
        raise AiServiceUnavailable("The AI service returned an unexpected answer.")
    return parsed


def _finish_reason(response: Any) -> str:
    candidates = getattr(response, "candidates", None) or []
    if not candidates:
        feedback = getattr(response, "prompt_feedback", None)
        block = getattr(feedback, "block_reason", None)
        return f"prompt blocked ({block})" if block else "no candidates"
    reason = getattr(candidates[0], "finish_reason", None)
    return str(getattr(reason, "name", reason) or "unknown")


def gemini_generate(
    client: Any,
    models: List[str],
    *,
    contents: Any,
    config: Any,
    expect_json: bool,
    purpose: str,
) -> str:
    """
    Calls Gemini with retries. A busy or rate-limited model is retried once after a
    short pause; a timeout, an empty or blocked answer (SAFETY, RECITATION, ...),
    broken JSON or an unavailable model moves on to the next model. An invalid or
    rejected key raises LlmConfigurationError at once; other non-transient API
    errors (bad request) raise RuntimeError.
    """
    last_problem = "no model configured"
    final_code = "ai_busy"
    model_error: Optional[LlmConfigurationError] = None
    for index, model_name in enumerate(models):
        for attempt in range(2):
            try:
                response = client.models.generate_content(
                    model=model_name, contents=contents, config=config
                )
            except Exception as exc:
                problem = setup_error("Gemini", "GEMINI_API_KEY", model_name, exc)
                if problem is not None:
                    logger.error("Gemini setup problem during %s: %s", purpose, problem)
                    if problem.code != "ai_model_unavailable":
                        raise problem from exc
                    model_error = problem
                    break  # the fallback model may still work
                if not is_transient_error(exc):
                    raise RuntimeError(
                        f"Gemini API error ({model_name}): {_status(exc)}: {sanitize_error(exc)}"
                    ) from exc
                final_code = "ai_quota_exceeded" if _QUOTA_RE.search(str(exc)) else "ai_busy"
                last_problem = f"{model_name}: {_status(exc)}: {sanitize_error(exc)}"
                logger.warning("Transient Gemini error during %s: %s", purpose, last_problem)
                if attempt == 0 and not _TIMEOUT_RE.search(str(exc)):
                    time.sleep(_RETRY_BACKOFF_SECONDS)
                    continue
                break  # a timeout already cost a full wait: try the next model

            final_code = "ai_busy"
            text = (response.text or "").strip()
            if not text:
                last_problem = f"{model_name}: empty response ({_finish_reason(response)})"
                logger.warning("Gemini returned no text during %s: %s", purpose, last_problem)
                break
            if not expect_json:
                return text
            text = _extract_json_block(text)
            try:
                json.loads(text)
            except ValueError:
                last_problem = (
                    f"{model_name}: invalid JSON ({_finish_reason(response)}, {len(text)} chars)"
                )
                logger.warning("Gemini returned unusable JSON during %s: %s", purpose, last_problem)
                break
            return text
    if model_error is not None and final_code == "ai_busy" and last_problem == "no model configured":
        raise model_error  # every configured model was unavailable
    raise AiServiceUnavailable(
        f"Gemini could not complete {purpose}: {last_problem}", code=final_code
    )


def gemini_models() -> List[str]:
    """Models to try in order: the configured model, its fallback, then the extra
    fallbacks. One overloaded model (503 "high demand") must not fail every request."""
    settings = get_settings()
    candidates = [
        settings.gemini_model,
        settings.gemini_fallback_model,
        *str(getattr(settings, "gemini_extra_fallback_models", "") or "").split(","),
    ]
    models: List[str] = []
    for name in (c.strip() for c in candidates):
        if name and name not in models:
            models.append(name)
    return models


class GeminiLlmProvider:
    provider_name = "gemini"

    def __init__(self) -> None:
        settings = get_settings()
        api_key = settings.gemini_api_key.strip()
        model = settings.gemini_model.strip()
        if not api_key or api_key == "MY_GEMINI_API_KEY":
            raise LlmConfigurationError(
                "GEMINI_API_KEY is not configured in .env. Please set GEMINI_API_KEY before calling Gemini."
            )
        if not model:
            raise LlmConfigurationError(
                "GEMINI_MODEL is not configured in .env (e.g., GEMINI_MODEL=gemini-2.5-flash)."
            )
        self.api_key = api_key
        self.models: List[str] = gemini_models()

    def generate_text(
        self,
        *,
        system_instruction: str,
        user_prompt: str,
        response_json_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        from google import genai
        from google.genai import types

        client = genai.Client(
            api_key=self.api_key,
            http_options=types.HttpOptions(timeout=AI_TIMEOUT_SECONDS * 1000),
        )
        config_kwargs: Dict[str, Any] = {
            "system_instruction": system_instruction,
        }
        if response_json_schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_schema"] = response_json_schema

        return gemini_generate(
            client,
            self.models,
            contents=user_prompt,
            config=types.GenerateContentConfig(**config_kwargs),
            expect_json=response_json_schema is not None,
            purpose="the document analysis" if response_json_schema else "the answer",
        )


class OpenAiLlmProvider:
    provider_name = "openai"

    def __init__(self) -> None:
        settings = get_settings()
        api_key = settings.openai_api_key.strip()
        model = settings.openai_model.strip()
        if not api_key:
            raise LlmConfigurationError(
                "OPENAI_API_KEY is not configured in .env. Please set OPENAI_API_KEY when LLM_PROVIDER=openai."
            )
        if not model:
            raise LlmConfigurationError(
                "OPENAI_MODEL is not configured in .env (e.g., OPENAI_MODEL=gpt-4o-mini)."
            )
        self.api_key = api_key
        self.model = model

    def generate_text(
        self,
        *,
        system_instruction: str,
        user_prompt: str,
        response_json_schema: Optional[Dict[str, Any]] = None,
    ) -> str:
        from openai import OpenAI

        # The SDK itself retries rate limits, timeouts and 5xx responses twice.
        client = OpenAI(api_key=self.api_key, timeout=AI_TIMEOUT_SECONDS)
        sys_content = system_instruction
        if response_json_schema is not None:
            sys_content += (
                "\n\nReturn ONLY valid JSON matching this JSON schema:\n"
                + json.dumps(response_json_schema)
            )

        kwargs: Dict[str, Any] = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": sys_content},
                {"role": "user", "content": user_prompt},
            ],
        }
        if response_json_schema is not None:
            kwargs["response_format"] = {"type": "json_object"}

        last_problem = ""
        for _attempt in range(2):
            try:
                resp = client.chat.completions.create(**kwargs)
            except Exception as exc:
                problem = setup_error("OpenAI", "OPENAI_API_KEY", self.model, exc)
                if problem is not None:
                    logger.error("OpenAI setup problem: %s", problem)
                    raise problem from exc
                if is_transient_error(exc):
                    raise AiServiceUnavailable(
                        f"OpenAI is unavailable: {_status(exc)}: {sanitize_error(exc)}",
                        code="ai_quota_exceeded" if _QUOTA_RE.search(str(exc)) else "ai_busy",
                    ) from exc
                raise
            choice = resp.choices[0]
            content = (choice.message.content or "").strip()
            if not content:
                last_problem = f"empty response ({choice.finish_reason})"
                continue
            if response_json_schema is None:
                return content
            content = _extract_json_block(content)
            try:
                json.loads(content)
                return content
            except ValueError:
                last_problem = f"invalid JSON ({choice.finish_reason})"
        raise AiServiceUnavailable(f"OpenAI returned no usable answer: {last_problem}")


def get_llm_provider(preferred: Optional[str] = None) -> LlmProvider:
    settings = get_settings()
    choice = (preferred or settings.llm_provider or "gemini").strip().lower()
    if choice == "openai":
        return OpenAiLlmProvider()
    if choice == "gemini":
        return GeminiLlmProvider()
    raise LlmConfigurationError(
        f"Unsupported LLM_PROVIDER='{choice}'. Supported providers: 'gemini', 'openai'."
    )
