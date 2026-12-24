from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, ValidationInfo, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables or .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_ENV: str = "development"
    DATABASE_URL: str = Field(..., min_length=1)
    MIGRATION_DATABASE_URL: str | None = None
    DB_POOL_SIZE: int = Field(default=5, ge=1, le=50)
    DB_MAX_OVERFLOW: int = Field(default=10, ge=0, le=50)
    DB_PREPARE_THRESHOLD: int | None = 5

    JWT_SECRET: str = Field(..., min_length=32)
    JWT_ALGORITHM: Literal["HS256"] = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = Field(default=60 * 24, ge=5)

    # Optional until M7 automation routes are enabled; M7 endpoints fail closed when unset.
    AUTOMATION_SECRET: str | None = None

    # Transactional email & frontend links (email verification and password recovery)
    FRONTEND_BASE_URL: str = "http://localhost:5173"
    EMAIL_VERIFICATION_EXPIRE_HOURS: int = Field(default=24, ge=1, le=168)
    PASSWORD_RESET_EXPIRE_MINUTES: int = Field(default=30, ge=5, le=1440)
    SMTP_HOST: str | None = None
    SMTP_PORT: int = Field(default=587, ge=1, le=65535)
    SMTP_USERNAME: str | None = None
    SMTP_PASSWORD: str | None = None
    SMTP_FROM_EMAIL: str = "no-reply@bcktrek.local"
    SMTP_USE_TLS: bool = True
    SMTP_USE_SSL: bool = False
    SHEETS_SYNC_WEBHOOK_URL: str | None = None
    CORS_ORIGINS: list[str] = ["http://localhost:5173"]

    @field_validator("JWT_SECRET")
    @classmethod
    def validate_jwt_secret(cls, v: str, info: ValidationInfo) -> str:
        cleaned = v.strip()
        if len(cleaned) < 32:
            raise ValueError("JWT_SECRET must contain at least 32 non-whitespace characters.")
        app_env = str((info.data or {}).get("APP_ENV") or "development").lower()
        if app_env != "development" and cleaned.startswith("dev-only-"):
            raise ValueError("JWT_SECRET cannot use a development placeholder outside development.")
        return cleaned

    @field_validator("AUTOMATION_SECRET", mode="before")
    @classmethod
    def validate_automation_secret(cls, v: str | None, info: ValidationInfo) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return None
        if len(cleaned) < 16:
            raise ValueError("AUTOMATION_SECRET must be at least 16 non-whitespace characters.")
        app_env = str((info.data or {}).get("APP_ENV") or "development").lower()
        if app_env != "development" and cleaned.startswith("dev-only-"):
            raise ValueError(
                "AUTOMATION_SECRET cannot use a development placeholder outside development."
            )
        return cleaned

    @field_validator("SHEETS_SYNC_WEBHOOK_URL", mode="before")
    @classmethod
    def validate_sheets_webhook_url(cls, v: str | None, info: ValidationInfo) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return None
        parsed = urlsplit(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("SHEETS_SYNC_WEBHOOK_URL must be a valid http or https URL.")
        app_env = str((info.data or {}).get("APP_ENV") or "development").lower()
        if app_env != "development" and parsed.scheme != "https":
            raise ValueError("SHEETS_SYNC_WEBHOOK_URL must use https outside development.")
        return cleaned

    @field_validator("FRONTEND_BASE_URL", mode="before")
    @classmethod
    def validate_frontend_base_url(cls, v: str | None) -> str:
        cleaned = (v or "http://localhost:5173").strip().rstrip("/")
        parsed = urlsplit(cleaned)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            raise ValueError("FRONTEND_BASE_URL must be a valid http or https URL.")
        return cleaned

    @property
    def effective_migration_url(self) -> str:
        return self.MIGRATION_DATABASE_URL or self.DATABASE_URL


@lru_cache
def get_settings() -> Settings:
    return Settings()
