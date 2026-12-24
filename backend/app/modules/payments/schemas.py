from datetime import date, datetime
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_serializer, field_validator

from app.core.schemas import (
    MAX_MONEY_AMOUNT,
    clean_optional_text,
    format_money,
    quantize_money,
)
from app.modules.payments.balance import FeeStatus

PaymentMethod = Literal["cash", "bank_transfer", "other"]


class PaymentCreateRequest(BaseModel):
    subscription_id: uuid.UUID
    amount: Decimal = Field(
        gt=0,
        le=MAX_MONEY_AMOUNT,
        max_digits=12,
        decimal_places=2,
        allow_inf_nan=False,
    )
    billing_period: date | None = None
    payment_method: PaymentMethod = "cash"
    note: str | None = Field(default=None, max_length=1000)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)

    @field_validator("amount")
    @classmethod
    def normalize_amount(cls, v: Decimal) -> Decimal:
        return quantize_money(v)

    @field_validator("billing_period")
    @classmethod
    def validate_billing_period_first_of_month(cls, v: date | None) -> date | None:
        if v is not None and v.day != 1:
            raise ValueError("billing_period must be the 1st day of a month (YYYY-MM-01).")
        return v

    @field_validator("idempotency_key", mode="before")
    @classmethod
    def validate_idempotency_key_non_blank(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if isinstance(v, str):
            stripped = v.strip()
            if not stripped:
                raise ValueError("idempotency_key cannot be blank.")
            return stripped
        return v

    @field_validator("note")
    @classmethod
    def clean_note(cls, v: str | None) -> str | None:
        return clean_optional_text(v)


class PaymentResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    tenant_id: uuid.UUID
    subscription_id: uuid.UUID
    customer_id: uuid.UUID
    amount: Decimal
    billing_period: date
    payment_method: str
    source: str
    note: str | None
    idempotency_key: str | None
    paid_at: datetime
    created_at: datetime

    @field_serializer("amount")
    def serialize_amount(self, value: Decimal) -> str:
        return format_money(value)


class BalanceSummarySchema(BaseModel):
    """Shared current-period fee balance fields serialized to fixed 2-decimal strings."""

    agreed_price: Decimal
    paid_this_month: Decimal
    pending_balance: Decimal
    fee_status: FeeStatus

    @field_serializer("agreed_price", "paid_this_month", "pending_balance")
    def serialize_money(self, value: Decimal) -> str:
        return format_money(value)


class PaymentRecordResult(BalanceSummarySchema):
    payment: PaymentResponse
    idempotent_replay: bool = False


class SubscriptionPaymentsResponse(BalanceSummarySchema):
    subscription_id: uuid.UUID
    billing_period: date
    can_record_payment: bool = True
    payments: list[PaymentResponse]
