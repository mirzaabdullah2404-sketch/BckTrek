from datetime import date
from decimal import Decimal
import logging
from typing import Any, Literal
from urllib.parse import urlsplit
import uuid

from fastapi import BackgroundTasks, HTTPException, status
import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import is_unique_violation
from app.modules.auth.models import Tenant
from app.modules.customers.models import Customer
from app.modules.payments.balance import (
    compute_fee_status,
    compute_pending_balance,
    get_paid_total_for_period,
    get_subscription_balance_summary,
    get_tenant_local_today,
    get_tenant_or_403,
    is_cancelled_in_current_period,
)
from app.modules.payments.models import Payment
from app.modules.payments.schemas import (
    PaymentCreateRequest,
    PaymentRecordResult,
    PaymentResponse,
    SubscriptionPaymentsResponse,
)
from app.modules.plans.models import Plan
from app.modules.subscriptions.models import ACTIVE_SUBSCRIPTION_STATUSES, Subscription

logger = logging.getLogger(__name__)


def _sanitize_webhook_target(webhook_url: str) -> str:
    parsed = urlsplit(webhook_url)
    return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"


def _sanitize_sheets_cell(value: str) -> str:
    """Neutralize spreadsheet formula/CSV injection in exported Google Sheets cells."""
    if value and value[0] in ("=", "+", "-", "@", "\t", "\r"):
        return f"'{value}"
    return value


def dispatch_sheets_sync(webhook_url: str, payload: dict[str, Any]) -> None:
    """Best-effort one-way Google Sheets webhook push executed in a FastAPI BackgroundTask."""
    settings = get_settings()
    if not settings.AUTOMATION_SECRET:
        logger.warning(
            "Skipping Google Sheets sync webhook for payment_id=%s because AUTOMATION_SECRET is unset.",
            payload.get("payment_id"),
        )
        return
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "X-Automation-Secret": settings.AUTOMATION_SECRET,
    }
    try:
        with httpx.Client(timeout=5.0, follow_redirects=False) as client:
            response = client.post(webhook_url, json=payload, headers=headers)
            response.raise_for_status()
    except Exception as exc:
        logger.warning(
            "Failed to dispatch Google Sheets sync webhook for payment_id=%s target=%s error=%s",
            payload.get("payment_id"),
            _sanitize_webhook_target(webhook_url),
            type(exc).__name__,
        )


def _find_by_idempotency_key(
    db: Session,
    tenant_id: uuid.UUID,
    idempotency_key: str | None,
) -> Payment | None:
    if idempotency_key is None:
        return None
    return db.scalars(
        select(Payment).where(
            Payment.tenant_id == tenant_id,
            Payment.idempotency_key == idempotency_key,
        )
    ).one_or_none()


def _build_replay_result(
    db: Session,
    tenant: Tenant,
    existing: Payment,
    payload: PaymentCreateRequest,
    source: Literal["web", "whatsapp"],
) -> PaymentRecordResult:
    if (
        existing.subscription_id != payload.subscription_id
        or existing.amount != payload.amount
        or existing.payment_method != payload.payment_method
        or existing.note != payload.note
        or existing.source != source
        or (payload.billing_period is not None and existing.billing_period != payload.billing_period)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Idempotency key already used with different payment details.",
        )
    sub = db.scalars(
        select(Subscription).where(
            Subscription.id == existing.subscription_id,
            Subscription.tenant_id == tenant.id,
        )
    ).one()
    summary = get_subscription_balance_summary(
        db,
        tenant,
        sub.id,
        sub.agreed_price,
        target_period=existing.billing_period,
    )
    return PaymentRecordResult(
        payment=PaymentResponse.model_validate(existing),
        agreed_price=summary.agreed_price,
        paid_this_month=summary.paid_this_month,
        pending_balance=summary.pending_balance,
        fee_status=summary.fee_status,
        idempotent_replay=True,
    )


def _replay_if_exists(
    db: Session,
    tenant: Tenant,
    payload: PaymentCreateRequest,
    source: Literal["web", "whatsapp"],
) -> PaymentRecordResult | None:
    existing = _find_by_idempotency_key(db, tenant.id, payload.idempotency_key)
    if existing is None:
        return None
    return _build_replay_result(db, tenant, existing, payload, source)


def _validate_subscription_payable(
    sub: Subscription,
    pending_before: Decimal,
    amount: Decimal,
    tenant_timezone: str,
    current_period: date,
) -> None:
    if sub.status in ACTIVE_SUBSCRIPTION_STATUSES:
        pass
    elif sub.status == "cancelled" and is_cancelled_in_current_period(
        sub.cancelled_at, tenant_timezone, current_period
    ):
        if pending_before == Decimal("0.00"):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cancelled subscription has no remaining pending balance.",
            )
    else:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot record payment for a cancelled or expired subscription.",
        )

    if amount > pending_before:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Payment amount exceeds remaining balance ({pending_before:.2f}).",
        )


def record_payment(
    db: Session,
    tenant_id: uuid.UUID,
    payload: PaymentCreateRequest,
    source: Literal["web", "whatsapp"] = "web",
    background_tasks: BackgroundTasks | None = None,
) -> tuple[PaymentRecordResult, bool]:
    """Append a cash/bank payment to the ledger; returns (result, created_new_row)."""
    tenant = get_tenant_or_403(db, tenant_id)

    # Fast-path idempotent replay check before taking row locks.
    fast_replay = _replay_if_exists(db, tenant, payload, source)
    if fast_replay is not None:
        return fast_replay, False

    local_today = get_tenant_local_today(tenant.timezone)
    current_period = local_today.replace(day=1)
    target_period = payload.billing_period or current_period
    if target_period != current_period:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Payments in v1.0 can only be recorded for the current billing month.",
        )

    # Lock order: Customer (FOR SHARE) -> Subscription (FOR UPDATE) -> Payment insert
    customer_id = db.scalars(
        select(Subscription.customer_id).where(
            Subscription.id == payload.subscription_id,
            Subscription.tenant_id == tenant_id,
        )
    ).one_or_none()
    if customer_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subscription not found.",
        )

    customer = db.scalars(
        select(Customer)
        .where(Customer.id == customer_id, Customer.tenant_id == tenant_id)
        .with_for_update(read=True)
    ).one()

    sub = db.scalars(
        select(Subscription)
        .where(Subscription.id == payload.subscription_id, Subscription.tenant_id == tenant_id)
        .with_for_update()
    ).one_or_none()
    if sub is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subscription not found.",
        )

    # Re-check idempotency after acquiring Subscription FOR UPDATE so concurrent retries
    # waiting on the lock replay cleanly with 200 instead of tripping overpayment/0-balance 400.
    locked_replay = _replay_if_exists(db, tenant, payload, source)
    if locked_replay is not None:
        return locked_replay, False

    paid_before = get_paid_total_for_period(db, tenant_id, sub.id, target_period)
    pending_before = compute_pending_balance(sub.agreed_price, paid_before)
    _validate_subscription_payable(
        sub=sub,
        pending_before=pending_before,
        amount=payload.amount,
        tenant_timezone=tenant.timezone,
        current_period=current_period,
    )

    payment = Payment(
        tenant_id=tenant_id,
        subscription_id=sub.id,
        customer_id=sub.customer_id,
        amount=payload.amount,
        billing_period=target_period,
        payment_method=payload.payment_method,
        source=source,
        note=payload.note,
        idempotency_key=payload.idempotency_key,
    )
    try:
        with db.begin_nested():
            db.add(payment)
            db.flush()
    except IntegrityError as exc:
        if payment in db:
            db.expunge(payment)
        if is_unique_violation(exc, "uq_payments_tenant_idempotency_key"):
            concurrent_replay = _replay_if_exists(db, tenant, payload, source)
            if concurrent_replay is not None:
                return concurrent_replay, False
        raise

    db.refresh(payment)
    paid_after = (paid_before + payload.amount).quantize(Decimal("0.01"))
    pending_after, fee_status = compute_fee_status(
        agreed_price=sub.agreed_price,
        paid_total=paid_after,
        billing_period=target_period,
        local_today=local_today,
        grace_period_days=tenant.grace_period_days,
    )

    result = PaymentRecordResult(
        payment=PaymentResponse.model_validate(payment),
        agreed_price=sub.agreed_price,
        paid_this_month=paid_after,
        pending_balance=pending_after,
        fee_status=fee_status,
        idempotent_replay=False,
    )

    settings = get_settings()
    webhook_url = settings.SHEETS_SYNC_WEBHOOK_URL
    sync_payload: dict[str, Any] | None = None
    if webhook_url and background_tasks is not None:
        plan_name = (
            db.scalars(
                select(Plan.name).where(
                    Plan.id == sub.plan_id,
                    Plan.tenant_id == tenant_id,
                )
            ).one_or_none()
            or ""
        )
        sync_payload = {
            "payment_id": str(payment.id),
            "tenant_id": str(tenant.id),
            "business_name": _sanitize_sheets_cell(tenant.business_name),
            "paid_at": payment.paid_at.isoformat(),
            "student_name": _sanitize_sheets_cell(customer.full_name),
            "plan_name": _sanitize_sheets_cell(plan_name),
            "amount": f"{payment.amount:.2f}",
            "currency": tenant.currency,
            "pending_balance": f"{pending_after:.2f}",
            "payment_method": payment.payment_method,
            "source": payment.source,
        }

    # Commit the ledger insert (and any enclosing state such as M7 prompt consumption)
    # before scheduling outbound webhook dispatch so uncommitted rows can never sync.
    db.commit()

    if sync_payload is not None and webhook_url and background_tasks is not None:
        background_tasks.add_task(dispatch_sheets_sync, webhook_url, sync_payload)

    return result, True


def list_subscription_payments(
    db: Session,
    tenant_id: uuid.UUID,
    subscription_id: uuid.UUID,
) -> SubscriptionPaymentsResponse:
    """Return current-month summary and reverse-chronological payment history for a subscription."""
    sub = db.scalars(
        select(Subscription).where(
            Subscription.id == subscription_id,
            Subscription.tenant_id == tenant_id,
        )
    ).one_or_none()
    if sub is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subscription not found.",
        )

    tenant = get_tenant_or_403(db, tenant_id)
    summary = get_subscription_balance_summary(db, tenant, sub.id, sub.agreed_price)

    is_active = sub.status in ACTIVE_SUBSCRIPTION_STATUSES
    is_current_cancelled = sub.status == "cancelled" and is_cancelled_in_current_period(
        sub.cancelled_at, tenant.timezone, summary.billing_period
    )
    if not is_active and not is_current_cancelled:
        pending_balance = Decimal("0.00")
        fee_status = "paid"
        can_record_payment = False
    else:
        pending_balance = summary.pending_balance
        fee_status = summary.fee_status
        can_record_payment = pending_balance > Decimal("0.00")

    payments = db.scalars(
        select(Payment)
        .where(
            Payment.tenant_id == tenant_id,
            Payment.subscription_id == subscription_id,
        )
        .order_by(Payment.paid_at.desc(), Payment.id.desc())
        .limit(500)
    ).all()

    return SubscriptionPaymentsResponse(
        subscription_id=sub.id,
        billing_period=summary.billing_period,
        agreed_price=summary.agreed_price,
        paid_this_month=summary.paid_this_month,
        pending_balance=pending_balance,
        fee_status=fee_status,
        can_record_payment=can_record_payment,
        payments=[PaymentResponse.model_validate(p) for p in payments],
    )
