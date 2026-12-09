from __future__ import annotations

import secrets
from functools import lru_cache
from pathlib import Path
from typing import List

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
      env_file=Path(__file__).resolve().parents[1] / ".env",
      env_file_encoding="utf-8",
      extra="ignore",
      populate_by_name=True,
    )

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

    # MongoDB Atlas (strictly defaults to separate nagrikai_dev database)
    mongodb_uri: str = Field(default="", alias="MONGODB_URI")
    mongodb_db_name: str = Field(default="nagrikai_dev", alias="MONGODB_DB_NAME")

    # JWT + bcrypt
    jwt_secret: str = Field(default="", alias="JWT_SECRET")
    jwt_algorithm: str = Field(default="HS256", alias="JWT_ALGORITHM")
    jwt_expire_days: int = Field(default=7, alias="JWT_EXPIRE_DAYS")

    # Modular LLM Provider (gemini primary | openai optional)
    llm_provider: str = Field(default="gemini", alias="LLM_PROVIDER")
    gemini_api_key: str = Field(default="", alias="GEMINI_API_KEY")
    gemini_model: str = Field(default="", alias="GEMINI_MODEL")
    gemini_fallback_model: str = Field(default="", alias="GEMINI_FALLBACK_MODEL")
    openai_api_key: str = Field(default="", alias="OPENAI_API_KEY")
    openai_model: str = Field(default="", alias="OPENAI_MODEL")

    # Modular OCR Provider (auto | gemini_vision | google_cloud_vision | tesseract)
    ocr_provider: str = Field(default="auto", alias="OCR_PROVIDER")
    google_cloud_vision_api_key: str = Field(default="", alias="GOOGLE_CLOUD_VISION_API_KEY")
    tesseract_cmd: str = Field(default="", alias="TESSERACT_CMD")
    tesseract_lang: str = Field(default="eng", alias="TESSERACT_LANG")

    # Modular Translation Provider (llm | google_translate)
    translation_provider: str = Field(default="llm", alias="TRANSLATION_PROVIDER")
    google_translate_api_key: str = Field(default="", alias="GOOGLE_TRANSLATE_API_KEY")

    # Extensible TTS hook (defaults to browser_web_speech)
    tts_provider: str = Field(default="browser_web_speech", alias="TTS_PROVIDER")
    gemini_tts_model: str = Field(default="", alias="GEMINI_TTS_MODEL")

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
