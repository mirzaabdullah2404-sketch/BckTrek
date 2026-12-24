from datetime import date
from decimal import Decimal
from typing import Literal
import uuid

from pydantic import BaseModel, Field, field_serializer

from app.core.schemas import format_money
from app.modules.payments.balance import FeeStatus

DashboardTab = Literal["all", "paid", "partial", "unpaid", "former"]
DashboardFeeStatus = FeeStatus | Literal["no_plan", "former"]


class DashboardSummaryResponse(BaseModel):
    billing_period: date
    active_students_count: int
    collected_this_month: Decimal
    total_pending: Decimal
    overdue_count: int

    @field_serializer("collected_this_month", "total_pending")
    def serialize_money(self, value: Decimal) -> str:
        return format_money(value)


class DashboardExitBalance(BaseModel):
    subscription_id: uuid.UUID
    plan_name: str
    agreed_price: Decimal
    paid_this_month: Decimal
    pending_balance: Decimal

    @field_serializer("agreed_price", "paid_this_month", "pending_balance")
    def serialize_money(self, value: Decimal) -> str:
        return format_money(value)


class DashboardStudentRow(BaseModel):
    customer_id: uuid.UUID
    full_name: str
    phone: str
    subscription_id: uuid.UUID | None
    settleable_subscription_id: uuid.UUID | None
    plan_name: str | None
    agreed_price: Decimal | None
    paid_this_month: Decimal
    pending_balance: Decimal | None
    fee_status: DashboardFeeStatus
    exit_balances: list[DashboardExitBalance] = Field(default_factory=list)

    @field_serializer("agreed_price", "pending_balance")
    def serialize_optional_money(self, value: Decimal | None) -> str | None:
        if value is None:
            return None
        return format_money(value)

    @field_serializer("paid_this_month")
    def serialize_paid(self, value: Decimal) -> str:
        return format_money(value)
