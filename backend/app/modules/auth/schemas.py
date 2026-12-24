from datetime import datetime
import re
from datetime import datetime
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.schemas import reject_explicit_nulls
from app.core.security import normalize_optional_phone

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")
_VALID_TIMEZONES = available_timezones()


def _validate_email(value: str) -> str:
    cleaned = value.strip().lower()
    if len(cleaned) > 254 or _CONTROL_CHARS_RE.search(cleaned) or not _EMAIL_RE.match(cleaned):
        raise ValueError("Enter a valid email address.")
    return cleaned


def _validate_timezone(value: str) -> str:
    cleaned = value.strip()
    if cleaned not in _VALID_TIMEZONES:
        raise ValueError(f"Invalid IANA timezone '{cleaned}'. Example: 'Asia/Karachi'.")
    try:
        ZoneInfo(cleaned)
    except (ZoneInfoNotFoundError, KeyError, ValueError) as exc:
        raise ValueError(f"Invalid IANA timezone '{cleaned}'. Example: 'Asia/Karachi'.") from exc
    return cleaned


def _validate_password_bytes(value: str) -> str:
    if len(value.encode("utf-8")) > 72:
        raise ValueError("Password must be at most 72 bytes.")
    return value


class RegisterRequest(BaseModel):
    business_name: str = Field(min_length=2, max_length=120)
    email: str
    password: str = Field(min_length=8, max_length=72)
    currency: str = Field(default="PKR", min_length=1, max_length=10)
    timezone: str = Field(default="Asia/Karachi", min_length=1, max_length=64)
    owner_whatsapp_number: str | None = None

    @field_validator("business_name")
    @classmethod
    def clean_business_name(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 2:
            raise ValueError("Business name must be at least 2 characters.")
        return cleaned

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        return _validate_email(v)

    @field_validator("password")
    @classmethod
    def validate_password_bytes(cls, v: str) -> str:
        return _validate_password_bytes(v)

    @field_validator("currency")
    @classmethod
    def clean_currency(cls, v: str) -> str:
        cleaned = v.strip().upper()
        if not cleaned:
            raise ValueError("Currency cannot be empty.")
        return cleaned

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str) -> str:
        return _validate_timezone(v)

    @field_validator("owner_whatsapp_number")
    @classmethod
    def validate_phone(cls, v: str | None) -> str | None:
        return normalize_optional_phone(v)


class LoginRequest(BaseModel):
    email: str
    password: str = Field(min_length=1, max_length=72)

    @field_validator("email")
    @classmethod
    def validate_email(cls, v: str) -> str:
        return _validate_email(v)

    @field_validator("password")
    @classmethod
    def validate_password_bytes(cls, v: str) -> str:
        return _validate_password_bytes(v)


class UserResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    email: str
    role: str
    email_verified: bool = False
    email_verified_at: datetime | None = None


class MessageResponse(BaseModel):
    message: str


class VerifyEmailRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=512)

    @field_validator("token", mode="before")
    @classmethod
    def normalize_token(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned or _CONTROL_CHARS_RE.search(cleaned):
            raise ValueError("Invalid verification token.")
        return cleaned


class VerifyEmailResponse(BaseModel):
    message: str
    email_verified: bool
    email_verified_at: datetime


class ResendVerificationRequest(BaseModel):
    email: str

    @field_validator("email", mode="before")
    @classmethod
    def validate_email(cls, v: str) -> str:
        return _validate_email(v)


class ForgotPasswordRequest(BaseModel):
    email: str

    @field_validator("email", mode="before")
    @classmethod
    def validate_email(cls, v: str) -> str:
        return _validate_email(v)


class ResetPasswordRequest(BaseModel):
    token: str = Field(..., min_length=16, max_length=512)
    new_password: str = Field(..., min_length=8, max_length=72)

    @field_validator("token", mode="before")
    @classmethod
    def normalize_token(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned or _CONTROL_CHARS_RE.search(cleaned):
            raise ValueError("Invalid password reset token.")
        return cleaned

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, v: str) -> str:
        return _validate_password_bytes(v)


class WorkspaceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    business_name: str
    currency: str
    timezone: str
    owner_whatsapp_number: str | None
    grace_period_days: int
    is_active: bool
    created_at: datetime


class AuthResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse
    workspace: WorkspaceResponse


class MeResponse(BaseModel):
    user: UserResponse
    workspace: WorkspaceResponse


class WorkspaceUpdateRequest(BaseModel):
    business_name: str | None = Field(default=None, min_length=2, max_length=120)
    currency: str | None = Field(default=None, min_length=1, max_length=10)
    timezone: str | None = Field(default=None, min_length=1, max_length=64)
    owner_whatsapp_number: str | None = None
    grace_period_days: int | None = Field(default=None, ge=0, le=28)

    @field_validator("business_name")
    @classmethod
    def clean_business_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if len(cleaned) < 2:
            raise ValueError("Business name must be at least 2 characters.")
        return cleaned

    @field_validator("currency")
    @classmethod
    def clean_currency(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip().upper()
        if not cleaned:
            raise ValueError("Currency cannot be empty.")
        return cleaned

    @field_validator("timezone")
    @classmethod
    def validate_timezone(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return _validate_timezone(v)

    @field_validator("owner_whatsapp_number")
    @classmethod
    def validate_phone(cls, v: str | None) -> str | None:
        return normalize_optional_phone(v)

    @model_validator(mode="after")
    def reject_null_required_fields(self) -> "WorkspaceUpdateRequest":
        reject_explicit_nulls(
            self, ("business_name", "currency", "timezone", "grace_period_days")
        )
        return self
