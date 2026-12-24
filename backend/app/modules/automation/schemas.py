from datetime import date
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, Field, field_serializer, field_validator

from app.core.schemas import clean_required_text, format_money
from app.core.security import normalize_phone


class AutomationCommandRequest(BaseModel):
    owner_whatsapp_number: str = Field(..., min_length=1, max_length=30)
    whatsapp_message_id: str = Field(..., min_length=1, max_length=128)
    message_text: str = Field(..., min_length=1, max_length=1000)

    @field_validator("owner_whatsapp_number")
    @classmethod
    def validate_owner_phone(cls, v: str) -> str:
        return normalize_phone(v)

    @field_validator("whatsapp_message_id", "message_text")
    @classmethod
    def clean_non_empty(cls, v: str) -> str:
        return clean_required_text(v)


class AutomationCommandResponse(BaseModel):
    ok: bool
    status: Literal[
        "executed",
        "disambiguation_required",
        "idempotent_replay",
        "not_found",
        "invalid_command",
        "error",
    ]
    command_type: Literal["PAID", "PRICE", "LEFT", "CHOICE"] | None = None
    reply_text: str
    recipient_phone: str | None = None
    receipt_text: str | None = None
    payment_id: uuid.UUID | None = None
    customer_id: uuid.UUID | None = None
    subscription_id: uuid.UUID | None = None
    pending_prompt_id: uuid.UUID | None = None


class DueReminderItem(BaseModel):
    tenant_id: uuid.UUID
    business_name: str
    customer_id: uuid.UUID
    student_name: str
    recipient_phone: str
    currency: str
    plan_name: str
    billing_period: date
    sent_date: date
    agreed_price: Decimal
    paid_this_month: Decimal
    pending_balance: Decimal
    message_text: str

    @field_serializer("agreed_price", "paid_this_month", "pending_balance")
    def serialize_money(self, value: Decimal) -> str:
        return format_money(value)


class ReminderMarkSentItem(BaseModel):
    tenant_id: uuid.UUID
    customer_id: uuid.UUID
    billing_period: date
    sent_date: date

    @field_validator("billing_period")
    @classmethod
    def validate_first_of_month(cls, v: date) -> date:
        if v.day != 1:
            raise ValueError("billing_period must be the 1st day of a month (YYYY-MM-01).")
        return v


class ReminderMarkSentResponse(BaseModel):
    inserted_count: int
    skipped_duplicates: int
