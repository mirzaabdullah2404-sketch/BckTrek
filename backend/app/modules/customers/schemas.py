from datetime import datetime
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_serializer,
    field_validator,
    model_validator,
)

from app.core.schemas import (
    clean_optional_text,
    clean_required_text,
    format_money,
    reject_explicit_nulls,
)
from app.core.security import normalize_optional_phone, normalize_phone


class CustomerCreateRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=120)
    phone: str = Field(min_length=1, max_length=30)
    guardian_name: str | None = Field(default=None, max_length=120)
    guardian_phone: str | None = Field(default=None, max_length=30)
    notes: str | None = Field(default=None, max_length=1000)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str) -> str:
        return clean_required_text(v, "Full name")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str) -> str:
        return normalize_phone(v)

    @field_validator("guardian_name", "notes")
    @classmethod
    def clean_optional_strings(cls, v: str | None) -> str | None:
        return clean_optional_text(v)

    @field_validator("guardian_phone")
    @classmethod
    def validate_guardian_phone(cls, v: str | None) -> str | None:
        return normalize_optional_phone(v)


class CustomerUpdateRequest(BaseModel):
    full_name: str | None = Field(default=None, min_length=1, max_length=120)
    phone: str | None = Field(default=None, min_length=1, max_length=30)
    guardian_name: str | None = Field(default=None, max_length=120)
    guardian_phone: str | None = Field(default=None, max_length=30)
    status: Literal["active", "inactive"] | None = None
    notes: str | None = Field(default=None, max_length=1000)
    cancellation_reason: str | None = Field(default=None, max_length=500)

    @field_validator("full_name")
    @classmethod
    def validate_full_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return clean_required_text(v, "Full name")

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return normalize_phone(v)

    @field_validator("guardian_name", "notes", "cancellation_reason")
    @classmethod
    def clean_optional_strings(cls, v: str | None) -> str | None:
        return clean_optional_text(v)

    @field_validator("guardian_phone")
    @classmethod
    def validate_guardian_phone(cls, v: str | None) -> str | None:
        return normalize_optional_phone(v)

    @model_validator(mode="after")
    def validate_patch_semantics(self) -> "CustomerUpdateRequest":
        reject_explicit_nulls(self, ("full_name", "phone", "status"))
        if self.cancellation_reason is not None and self.status != "inactive":
            raise ValueError("cancellation_reason can only be set when status is 'inactive'.")
        return self


class ActiveSubscriptionSummary(BaseModel):
    id: uuid.UUID
    plan_id: uuid.UUID
    plan_name: str
    agreed_price: Decimal
    discount_note: str | None
    status: str

    @field_serializer("agreed_price")
    def serialize_agreed_price(self, value: Decimal) -> str:
        return format_money(value)


class CustomerResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    full_name: str
    phone: str
    guardian_name: str | None
    guardian_phone: str | None
    status: str
    notes: str | None
    created_at: datetime
    active_subscription: ActiveSubscriptionSummary | None = None


class CustomerDetailResponse(CustomerResponse):
    pass
