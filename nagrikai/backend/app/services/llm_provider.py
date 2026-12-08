from __future__ import annotations

import json
import logging
import re
from typing import Any, Dict, List, Optional, Protocol

from app.config import get_settings

logger = logging.getLogger("nagrikai.llm")

# Upper bound for one AI call, so a hung provider can't hold a request forever.
AI_TIMEOUT_SECONDS = 90


class LlmConfigurationError(RuntimeError):
    """Raised when the selected LLM provider lacks explicit API key or model configuration."""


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


def _extract_json_block(raw: str) -> str:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    return text.strip()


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
        self.models: List[str] = [model]
        fallback = settings.gemini_fallback_model.strip()
        if fallback and fallback != model:
            self.models.append(fallback)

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

        config = types.GenerateContentConfig(**config_kwargs)

        last_err: Optional[Exception] = None
        for idx, model_name in enumerate(self.models):
            try:
                response = client.models.generate_content(
                    model=model_name,
                    contents=user_prompt,
                    config=config,
                )
                return _extract_json_block(response.text or "") if response_json_schema else (response.text or "").strip()
            except Exception as exc:
                last_err = exc
                msg = str(exc)
                transient = bool(
                    re.search(
                        r"503|429|UNAVAILABLE|RESOURCE_EXHAUSTED|high demand|overloaded|timeout",
                        msg,
                        re.IGNORECASE,
                    )
                )
                if not transient or idx == len(self.models) - 1:
                    raise RuntimeError(f"Gemini API error ({model_name}): {msg}") from exc
                logger.warning("Transient Gemini error on %s, retrying fallback: %s", model_name, msg)

        raise RuntimeError(str(last_err or "Gemini generation failed."))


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

        resp = client.chat.completions.create(**kwargs)
        content = resp.choices[0].message.content or ""
        return _extract_json_block(content) if response_json_schema else content.strip()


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
