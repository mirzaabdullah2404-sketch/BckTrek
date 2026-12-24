from datetime import UTC, datetime
import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import is_unique_violation
from app.modules.customers.models import Customer
from app.modules.payments.balance import (
    get_current_billing_period,
    get_paid_total_for_period,
    get_subscription_balance_summary,
    get_tenant_local_today,
    get_tenant_or_403,
    is_cancelled_in_current_period,
)
from app.modules.plans.models import Plan
from app.modules.plans.service import _raise_on_duplicate_plan_name
from app.modules.subscriptions.models import ACTIVE_SUBSCRIPTION_STATUSES, Subscription
from app.modules.subscriptions.schemas import (
    ExitSummaryResponse,
    SubscriptionCancelRequest,
    SubscriptionCreateRequest,
    SubscriptionResponse,
    SubscriptionUpdateRequest,
)


def _to_response(sub: Subscription, plan_name: str) -> SubscriptionResponse:
    return SubscriptionResponse(
        id=sub.id,
        tenant_id=sub.tenant_id,
        customer_id=sub.customer_id,
        plan_id=sub.plan_id,
        plan_name=plan_name,
        agreed_price=sub.agreed_price,
        discount_note=sub.discount_note,
        billing_anchor_day=sub.billing_anchor_day,
        status=sub.status,
        started_at=sub.started_at,
        cancelled_at=sub.cancelled_at,
        cancellation_reason=sub.cancellation_reason,
        created_at=sub.created_at,
    )


def list_subscriptions(
    db: Session,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID | None = None,
) -> list[SubscriptionResponse]:
    """List tenant subscriptions (optionally filtered by customer), newest first."""
    stmt = (
        select(Subscription, Plan.name)
        .join(
            Plan,
            and_(
                Plan.tenant_id == Subscription.tenant_id,
                Plan.id == Subscription.plan_id,
            ),
        )
        .where(Subscription.tenant_id == tenant_id)
    )
    if customer_id is not None:
        stmt = stmt.where(Subscription.customer_id == customer_id)

    stmt = stmt.order_by(Subscription.created_at.desc(), Subscription.id.desc()).limit(200)
    rows = db.execute(stmt).all()
    return [_to_response(sub, plan_name) for sub, plan_name in rows]


def create_subscription(
    db: Session,
    tenant_id: uuid.UUID,
    payload: SubscriptionCreateRequest,
) -> SubscriptionResponse:
    """Assign an existing plan or atomically create a custom plan and assign it."""
    plan: Plan | None = None
    if payload.plan_id is not None:
        # Global lock order for existing records: Plan -> Customer -> Subscription
        plan = db.scalars(
            select(Plan)
            .where(Plan.id == payload.plan_id, Plan.tenant_id == tenant_id)
            .with_for_update(read=True)
        ).one_or_none()
        if plan is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Plan not found.",
            )
        if not plan.is_active:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot assign an archived plan.",
            )

    customer = db.scalars(
        select(Customer)
        .where(Customer.id == payload.customer_id, Customer.tenant_id == tenant_id)
        .with_for_update()
    ).one_or_none()
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found.",
        )
    if customer.status != "active":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot assign a subscription to an inactive customer.",
        )

    sub: Subscription | None = None
    try:
        with db.begin_nested():
            if payload.custom_plan is not None:
                plan = Plan(
                    tenant_id=tenant_id,
                    name=payload.custom_plan.name,
                    default_price=payload.custom_plan.default_price,
                    billing_cycle_days=payload.custom_plan.billing_cycle_days,
                    is_active=True,
                )
                db.add(plan)
                db.flush()

            assert plan is not None
            agreed_price = (
                payload.agreed_price if payload.agreed_price is not None else plan.default_price
            )
            sub = Subscription(
                tenant_id=tenant_id,
                customer_id=customer.id,
                plan_id=plan.id,
                agreed_price=agreed_price,
                discount_note=payload.discount_note,
                billing_anchor_day=1,
                status="active",
            )
            db.add(sub)
            db.flush()
    except IntegrityError as exc:
        if sub is not None and sub in db:
            db.expunge(sub)
        if payload.custom_plan is not None and plan is not None and plan in db:
            db.expunge(plan)
        if payload.custom_plan is not None:
            _raise_on_duplicate_plan_name(exc)
        if is_unique_violation(exc, "uq_subscriptions_one_active_per_customer"):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Student already has an active subscription.",
            ) from exc
        raise

    assert plan is not None and sub is not None
    db.refresh(sub)
    return _to_response(sub, plan.name)


def update_subscription(
    db: Session,
    tenant_id: uuid.UUID,
    subscription_id: uuid.UUID,
    payload: SubscriptionUpdateRequest,
) -> SubscriptionResponse:
    """Update agreed_price or discount_note on an active subscription."""
    row = db.execute(
        select(Subscription, Plan.name)
        .join(
            Plan,
            and_(
                Plan.tenant_id == Subscription.tenant_id,
                Plan.id == Subscription.plan_id,
            ),
        )
        .where(Subscription.id == subscription_id, Subscription.tenant_id == tenant_id)
        .with_for_update(of=Subscription)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subscription not found.",
        )

    sub, plan_name = row
    if sub.status not in ACTIVE_SUBSCRIPTION_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot modify an inactive or cancelled subscription.",
        )

    updates = payload.model_dump(exclude_unset=True)
    if "agreed_price" in updates:
        tenant = get_tenant_or_403(db, tenant_id)
        current_period = get_current_billing_period(tenant.timezone)
        paid_this_month = get_paid_total_for_period(db, tenant_id, sub.id, current_period)
        if updates["agreed_price"] < paid_this_month:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Agreed price cannot be lower than amount already paid this month "
                    f"({paid_this_month:.2f})."
                ),
            )

    changed = False
    for field, value in updates.items():
        if getattr(sub, field) != value:
            setattr(sub, field, value)
            changed = True

    if changed:
        db.flush()
        db.refresh(sub)

    return _to_response(sub, plan_name)


def get_exit_summary(
    db: Session,
    tenant_id: uuid.UUID,
    subscription_id: uuid.UUID,
) -> ExitSummaryResponse:
    """Return current-month paid/pending math before or during current-period exit settlement."""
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
    local_today = get_tenant_local_today(tenant.timezone)
    current_period = local_today.replace(day=1)

    if sub.status == "cancelled" and not is_cancelled_in_current_period(
        sub.cancelled_at, tenant.timezone, current_period
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Subscription was cancelled in a prior billing period.",
        )

    summary = get_subscription_balance_summary(
        db,
        tenant,
        sub.id,
        sub.agreed_price,
        target_period=current_period,
    )
    return ExitSummaryResponse(
        subscription_id=sub.id,
        billing_period=summary.billing_period,
        agreed_price=summary.agreed_price,
        paid_this_month=summary.paid_this_month,
        pending_balance=summary.pending_balance,
        fee_status=summary.fee_status,
    )


def cancel_subscription(
    db: Session,
    tenant_id: uuid.UUID,
    subscription_id: uuid.UUID,
    payload: SubscriptionCancelRequest,
) -> SubscriptionResponse:
    """Cancel an active subscription, recording timestamp and optional reason."""
    row = db.execute(
        select(Subscription, Plan.name)
        .join(
            Plan,
            and_(
                Plan.tenant_id == Subscription.tenant_id,
                Plan.id == Subscription.plan_id,
            ),
        )
        .where(Subscription.id == subscription_id, Subscription.tenant_id == tenant_id)
        .with_for_update(of=Subscription)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subscription not found.",
        )

    sub, plan_name = row
    if sub.status not in ACTIVE_SUBSCRIPTION_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Subscription is already cancelled or expired.",
        )

    sub.status = "cancelled"
    sub.cancelled_at = datetime.now(UTC)
    sub.cancellation_reason = payload.cancellation_reason
    db.flush()
    db.refresh(sub)
    return _to_response(sub, plan_name)
