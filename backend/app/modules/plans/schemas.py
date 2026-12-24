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
    MAX_MONEY_AMOUNT,
    clean_required_text,
    format_money,
    quantize_money,
    quantize_optional_money,
    reject_explicit_nulls,
)


class PlanCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    default_price: Decimal = Field(
        ge=0,
        le=MAX_MONEY_AMOUNT,
        max_digits=12,
        decimal_places=2,
        allow_inf_nan=False,
    )
    billing_cycle_days: Literal[30] = 30

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        return clean_required_text(v, "Plan name")

    @field_validator("default_price")
    @classmethod
    def normalize_price(cls, v: Decimal) -> Decimal:
        return quantize_money(v)


class PlanUpdateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    default_price: Decimal | None = Field(
        default=None,
        ge=0,
        le=MAX_MONEY_AMOUNT,
        max_digits=12,
        decimal_places=2,
        allow_inf_nan=False,
    )
    is_active: bool | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        return clean_required_text(v, "Plan name")

    @field_validator("default_price")
    @classmethod
    def normalize_price(cls, v: Decimal | None) -> Decimal | None:
        return quantize_optional_money(v)

    @model_validator(mode="after")
    def reject_null_required_fields(self) -> "PlanUpdateRequest":
        reject_explicit_nulls(self, ("name", "default_price", "is_active"))
        return self


class PlanResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    name: str
    default_price: Decimal
    billing_cycle_days: int
    is_active: bool
    created_at: datetime

    @field_serializer("default_price")
    def serialize_default_price(self, value: Decimal) -> str:
        return format_money(value)
