from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Literal
import uuid
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.auth.models import Tenant
from app.modules.payments.models import Payment

FeeStatus = Literal["paid", "partial", "due", "overdue"]


@dataclass(frozen=True, slots=True)
class BalanceSummary:
    """Computed billing-period fee summary for a subscription."""

    billing_period: date
    local_today: date
    agreed_price: Decimal
    paid_this_month: Decimal
    pending_balance: Decimal
    fee_status: FeeStatus


def get_tenant_or_403(db: Session, tenant_id: uuid.UUID) -> Tenant:
    """Return active tenant or fail closed with 403 if missing or deactivated."""
    tenant = db.get(Tenant, tenant_id)
    if tenant is None or not tenant.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Workspace not found or inactive.",
        )
    return tenant


def get_tenant_local_now(tenant_timezone: str) -> datetime:
    """Return current timezone-aware datetime in the tenant's IANA timezone."""
    return datetime.now(ZoneInfo(tenant_timezone))


def get_tenant_local_today(tenant_timezone: str) -> date:
    """Return today's calendar date in the tenant's IANA timezone."""
    return datetime.now(ZoneInfo(tenant_timezone)).date()


def get_current_billing_period(tenant_timezone: str) -> date:
    """Return the 1st-of-month DATE (YYYY-MM-01) in the tenant's IANA timezone."""
    return get_tenant_local_today(tenant_timezone).replace(day=1)


def get_tenant_period_dates(tenant_timezone: str) -> tuple[date, date]:
    """Return (local_today, current_period) in the tenant's IANA timezone."""
    local_today = get_tenant_local_today(tenant_timezone)
    return local_today, local_today.replace(day=1)


def is_subscription_billable_in_period(
    sub_status: str,
    cancelled_at: datetime | None,
    tenant_timezone: str,
    current_period: date,
) -> bool:
    """Return True if a subscription can have a pending balance in current_period."""
    if sub_status in ("active", "past_due"):
        return True
    return sub_status == "cancelled" and is_cancelled_in_current_period(
        cancelled_at, tenant_timezone, current_period
    )


def get_billing_period_utc_bounds(
    tenant_timezone: str,
    billing_period: date,
) -> tuple[datetime, datetime]:
    """Return [start_utc, end_utc) instants for a calendar month in tenant_timezone."""
    tz = ZoneInfo(tenant_timezone)
    month_start = billing_period.replace(day=1)
    next_month_start = (month_start + timedelta(days=32)).replace(day=1)
    start_utc = datetime(
        month_start.year, month_start.month, 1, 0, 0, 0, tzinfo=tz
    ).astimezone(UTC)
    end_utc = datetime(
        next_month_start.year, next_month_start.month, 1, 0, 0, 0, tzinfo=tz
    ).astimezone(UTC)
    return start_utc, end_utc


def is_cancelled_in_current_period(
    cancelled_at: datetime | None,
    tenant_timezone: str,
    current_period: date,
) -> bool:
    """Return True when a UTC cancelled_at timestamp falls within current_period in tenant_timezone."""
    if cancelled_at is None:
        return False
    local_cancel_date = cancelled_at.astimezone(ZoneInfo(tenant_timezone)).date()
    return local_cancel_date.replace(day=1) == current_period


def get_paid_total_for_period(
    db: Session,
    tenant_id: uuid.UUID,
    subscription_id: uuid.UUID,
    billing_period: date,
) -> Decimal:
    """Return exact SUM(payments.amount) for a subscription and billing_period."""
    total = db.execute(
        select(func.coalesce(func.sum(Payment.amount), Decimal("0.00"))).where(
            Payment.tenant_id == tenant_id,
            Payment.subscription_id == subscription_id,
            Payment.billing_period == billing_period,
        )
    ).scalar_one()
    return Decimal(total).quantize(Decimal("0.01"))


def paid_by_subscription_subquery(tenant_id: uuid.UUID, billing_period: date):
    """Return aggregated per-subscription payments subquery for a tenant and billing_period."""
    return (
        select(
            Payment.subscription_id.label("sub_id"),
            func.coalesce(func.sum(Payment.amount), Decimal("0.00")).label("paid_total"),
        )
        .where(
            Payment.tenant_id == tenant_id,
            Payment.billing_period == billing_period,
        )
        .group_by(Payment.subscription_id)
        .subquery()
    )


def compute_pending_balance(agreed_price: Decimal, paid_total: Decimal) -> Decimal:
    """Return non-negative remaining balance quantized to 2 decimal places."""
    return max(Decimal("0.00"), agreed_price - paid_total).quantize(Decimal("0.01"))


def compute_fee_status(
    agreed_price: Decimal,
    paid_total: Decimal,
    billing_period: date,
    local_today: date,
    grace_period_days: int,
) -> tuple[Decimal, FeeStatus]:
    """Compute (pending_balance, fee_status) cleanly without negative balances."""
    pending = compute_pending_balance(agreed_price, paid_total)
    current_period = local_today.replace(day=1)

    if pending == Decimal("0.00"):
        return pending, "paid"
    if paid_total > Decimal("0.00"):
        return pending, "partial"
    if billing_period < current_period or local_today.day > grace_period_days:
        return pending, "overdue"
    return pending, "due"


def get_subscription_balance_summary(
    db: Session,
    tenant: Tenant,
    subscription_id: uuid.UUID,
    agreed_price: Decimal,
    target_period: date | None = None,
) -> BalanceSummary:
    """Compute current-period (or target_period) balance and status for a subscription."""
    local_today = get_tenant_local_today(tenant.timezone)
    billing_period = target_period or local_today.replace(day=1)
    paid_this_month = get_paid_total_for_period(db, tenant.id, subscription_id, billing_period)
    pending_balance, fee_status = compute_fee_status(
        agreed_price=agreed_price,
        paid_total=paid_this_month,
        billing_period=billing_period,
        local_today=local_today,
        grace_period_days=tenant.grace_period_days,
    )
    return BalanceSummary(
        billing_period=billing_period,
        local_today=local_today,
        agreed_price=agreed_price,
        paid_this_month=paid_this_month,
        pending_balance=pending_balance,
        fee_status=fee_status,
    )
