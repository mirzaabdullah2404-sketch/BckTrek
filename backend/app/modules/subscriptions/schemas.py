from datetime import date, datetime
from decimal import Decimal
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
    clean_optional_text,
    format_money,
    quantize_optional_money,
    reject_explicit_nulls,
)
from app.modules.payments.schemas import BalanceSummarySchema
from app.modules.plans.schemas import PlanCreateRequest


class SubscriptionCreateRequest(BaseModel):
    customer_id: uuid.UUID
    plan_id: uuid.UUID | None = None
    custom_plan: PlanCreateRequest | None = None
    agreed_price: Decimal | None = Field(
        default=None,
        ge=0,
        le=MAX_MONEY_AMOUNT,
        max_digits=12,
        decimal_places=2,
        allow_inf_nan=False,
    )
    discount_note: str | None = Field(default=None, max_length=500)

    @field_validator("agreed_price")
    @classmethod
    def normalize_agreed_price(cls, v: Decimal | None) -> Decimal | None:
        return quantize_optional_money(v)

    @field_validator("discount_note")
    @classmethod
    def clean_note(cls, v: str | None) -> str | None:
        return clean_optional_text(v)

    @model_validator(mode="after")
    def validate_plan_source(self) -> "SubscriptionCreateRequest":
        if (self.plan_id is None) == (self.custom_plan is None):
            raise ValueError("Provide either plan_id or custom_plan, not both.")
        return self


class SubscriptionUpdateRequest(BaseModel):
    agreed_price: Decimal | None = Field(
        default=None,
        ge=0,
        le=MAX_MONEY_AMOUNT,
        max_digits=12,
        decimal_places=2,
        allow_inf_nan=False,
    )
    discount_note: str | None = Field(default=None, max_length=500)

    @field_validator("agreed_price")
    @classmethod
    def normalize_agreed_price(cls, v: Decimal | None) -> Decimal | None:
        return quantize_optional_money(v)

    @field_validator("discount_note")
    @classmethod
    def clean_note(cls, v: str | None) -> str | None:
        return clean_optional_text(v)

    @model_validator(mode="after")
    def reject_null_required_fields(self) -> "SubscriptionUpdateRequest":
        reject_explicit_nulls(self, ("agreed_price",))
        return self


class SubscriptionCancelRequest(BaseModel):
    cancellation_reason: str | None = Field(default=None, max_length=500)

    @field_validator("cancellation_reason")
    @classmethod
    def clean_reason(cls, v: str | None) -> str | None:
        return clean_optional_text(v)


class SubscriptionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    customer_id: uuid.UUID
    plan_id: uuid.UUID
    plan_name: str
    agreed_price: Decimal
    discount_note: str | None
    billing_anchor_day: int
    status: str
    started_at: datetime
    cancelled_at: datetime | None
    cancellation_reason: str | None
    created_at: datetime

    @field_serializer("agreed_price")
    def serialize_agreed_price(self, value: Decimal) -> str:
        return format_money(value)


class ExitSummaryResponse(BalanceSummarySchema):
    subscription_id: uuid.UUID
    billing_period: date
