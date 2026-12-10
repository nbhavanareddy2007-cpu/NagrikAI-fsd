from __future__ import annotations

import os
import secrets
from functools import lru_cache
from pathlib import Path
from typing import List, Tuple

from dotenv import dotenv_values
from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
# The one MongoDB Atlas database shared by local development and the deployed backend.
DEFAULT_DB_NAME = "NagrikAI_fsd"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
      env_file=ENV_FILE,
      env_file_encoding="utf-8",
      extra="ignore",
      populate_by_name=True,
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> Tuple[PydanticBaseSettingsSource, ...]:
        # The project's backend/.env wins over variables inherited from the OS, so a
        # stale machine-wide GEMINI_API_KEY cannot silently replace the configured one.
        # Hosted deployments have no .env file and are configured by environment only.
        return init_settings, dotenv_settings, env_settings, file_secret_settings

    app_env: str = Field(default="development", alias="APP_ENV")
    host: str = Field(default="0.0.0.0", alias="HOST")
    port: int = Field(default=8000, alias="PORT")
    cors_origins: str = Field(
        default=(
            "http://localhost:5500,http://127.0.0.1:5500,http://localhost:3000,"
            "http://127.0.0.1:5501,http://localhost:5501"
        ),
        alias="CORS_ORIGINS",
    )
    max_upload_mb: int = Field(default=12, alias="MAX_UPLOAD_MB")

    # MongoDB Atlas: local and deployed backends share DEFAULT_DB_NAME
    mongodb_uri: str = Field(default="", alias="MONGODB_URI")
    mongodb_db_name: str = Field(default=DEFAULT_DB_NAME, alias="MONGODB_DB_NAME")

    # JWT + bcrypt
    jwt_secret: str = Field(default="", alias="JWT_SECRET")
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_expire_days: int = Field(default=7, alias="JWT_EXPIRE_DAYS")

    # Modular LLM Provider (gemini primary | openai optional)
    llm_provider: str = Field(default="gemini", alias="LLM_PROVIDER")
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="", alias="GEMINI_MODEL")
    gemini_fallback_model: str = Field(default="", alias="GEMINI_FALLBACK_MODEL")
    # Tried after GEMINI_MODEL and GEMINI_FALLBACK_MODEL when those are overloaded (503)
    # or unavailable. Comma-separated; models this key cannot use are skipped.
    gemini_extra_fallback_models: str = Field(
        default="gemini-3.1-flash-lite,gemini-3.5-flash", alias="GEMINI_EXTRA_FALLBACK_MODELS"
    )
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_model: str = Field(default="", alias="OPENAI_MODEL")
    # Upper bound for one AI call. Long documents answered in Indian languages can
    # take well over a minute, so the default leaves room for them.
    ai_timeout_seconds: int = Field(default=120, alias="AI_TIMEOUT_SECONDS")

    # Modular OCR Provider (auto | gemini_vision | google_cloud_vision | tesseract)
    ocr_provider: str = Field(default="auto", alias="OCR_PROVIDER")
    google_cloud_vision_api_key: str = Field(default="", alias="GOOGLE_CLOUD_VISION_API_KEY")
    tesseract_cmd: str = Field(default="", alias="TESSERACT_CMD")
    tesseract_lang: str = Field(default="eng", alias="TESSERACT_LANG")
    # Scanned PDF pages sent to OCR per document (each page is one OCR call).
    ocr_max_pages: int = Field(default=10, alias="OCR_MAX_PAGES")

    # Modular Translation Provider (llm | google_translate)
    translation_provider: str = Field(default="llm", alias="TRANSLATION_PROVIDER")
    google_translate_api_key: str = Field(default="", alias="GOOGLE_TRANSLATE_API_KEY")

    # Extensible TTS hook (defaults to browser_web_speech)
    tts_provider: str = Field(default="browser_web_speech", alias="TTS_PROVIDER")
    gemini_tts_model: str = Field(default="", alias="GEMINI_TTS_MODEL")
    # Voice models tried, in order, when GEMINI_TTS_MODEL is over quota or overloaded.
    gemini_tts_fallback_models: str = Field(
        default="gemini-3.8-flash-lite-tts,gemini-3.8-flash-tts", alias="GEMINI_TTS_FALLBACK_MODELS"
    )
    # Optional extra Gemini API keys for voice only, comma-separated, tried in order after
    # GEMINI_API_KEY when its voice quota is used up. Gemini quotas belong to a Google
    # Cloud project, so a key adds capacity only if it comes from a different project.
    gemini_tts_api_keys: str = Field(default="", alias="GEMINI_TTS_API_KEYS")

    # Optional SMTP email alerts
    smtp_host: str = Field(default="", alias="SMTP_HOST")
    smtp_port: int = Field(default=587, alias="SMTP_PORT")
    smtp_user: str = Field(default="", alias="SMTP_USER")
    smtp_pass: str = Field(default="", alias="SMTP_PASS")
    smtp_from: str = Field(default="", alias="SMTP_FROM")
    smtp_use_tls: bool = Field(default=True, alias="SMTP_USE_TLS")

    # Optional Web Push (VAPID) configuration
    vapid_public_key: str = Field(default="", alias="VAPID_PUBLIC_KEY")
    vapid_private_key: str = Field(default="", alias="VAPID_PRIVATE_KEY")
    vapid_subject: str = Field(default="", alias="VAPID_SUBJECT")

    @property
    def is_production(self) -> bool:
        return self.app_env.strip().lower() == "production"

    @model_validator(mode="after")
    def _require_stable_jwt_secret(self) -> "Settings":
        if not self.jwt_secret.strip():
            if self.is_production:
                # A random secret would log every user out on each restart.
                raise ValueError("JWT_SECRET must be set when APP_ENV=production.")
            self.jwt_secret = secrets.token_hex(32)
        return self

    @property
    def cors_origin_list(self) -> List[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024

    @property
    def data_dir(self) -> Path:
        return Path(__file__).resolve().parent / "data"

    @property
    def push_configured(self) -> bool:
        return bool(
            self.vapid_public_key.strip()
            and self.vapid_private_key.strip()
            and self.vapid_subject.strip()
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()


def env_overrides_ignored() -> List[str]:
    """Names set to a different value in the OS environment than in backend/.env.
    .env wins; callers log these names (never the values) to explain the choice."""
    if not ENV_FILE.exists():
        return []
    file_values = dotenv_values(ENV_FILE, encoding="utf-8")
    return sorted(
        name
        for name, value in file_values.items()
        if value is not None
        and os.environ.get(name) is not None
        and os.environ[name].strip() != value.strip()
    )
