from datetime import UTC, datetime
import re
from typing import Literal
import uuid

from fastapi import HTTPException, status
from sqlalchemy import and_, or_, select
from sqlalchemy.orm import Session

from app.modules.customers.models import Customer
from app.modules.customers.schemas import (
    ActiveSubscriptionSummary,
    CustomerCreateRequest,
    CustomerDetailResponse,
    CustomerResponse,
    CustomerUpdateRequest,
)
from app.modules.plans.models import Plan
from app.modules.subscriptions.models import ACTIVE_SUBSCRIPTION_STATUSES, Subscription


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _build_active_subscription_summary(
    sub: Subscription | None,
    plan_name: str | None,
) -> ActiveSubscriptionSummary | None:
    if sub is None or plan_name is None:
        return None
    return ActiveSubscriptionSummary(
        id=sub.id,
        plan_id=sub.plan_id,
        plan_name=plan_name,
        agreed_price=sub.agreed_price,
        discount_note=sub.discount_note,
        status=sub.status,
    )


def list_customers(
    db: Session,
    tenant_id: uuid.UUID,
    status_filter: Literal["active", "inactive", "all"] = "active",
    q: str | None = None,
) -> list[CustomerResponse]:
    """List students with dual-layer tenant isolation, active plan summary, and search."""
    stmt = (
        select(Customer, Subscription, Plan.name)
        .outerjoin(
            Subscription,
            and_(
                Subscription.tenant_id == Customer.tenant_id,
                Subscription.customer_id == Customer.id,
                Subscription.status.in_(ACTIVE_SUBSCRIPTION_STATUSES),
            ),
        )
        .outerjoin(
            Plan,
            and_(
                Plan.tenant_id == Subscription.tenant_id,
                Plan.id == Subscription.plan_id,
            ),
        )
        .where(Customer.tenant_id == tenant_id)
    )
    if status_filter != "all":
        stmt = stmt.where(Customer.status == status_filter)

    search = (q or "").strip()
    if search:
        escaped = _escape_like(search)
        predicates = [
            Customer.full_name.ilike(f"%{escaped}%", escape="\\"),
            Customer.guardian_name.ilike(f"%{escaped}%", escape="\\"),
        ]
        digits = re.sub(r"\D", "", search)
        if digits.startswith("00"):
            digits = digits[2:]
        if len(digits) >= 3:
            predicates.append(Customer.phone.contains(digits))
            predicates.append(Customer.guardian_phone.contains(digits))
            if digits.startswith("03"):
                pk_digits = f"92{digits[1:]}"
                predicates.append(Customer.phone.contains(pk_digits))
                predicates.append(Customer.guardian_phone.contains(pk_digits))
        stmt = stmt.where(or_(*predicates))

    stmt = stmt.order_by(Customer.created_at.desc(), Customer.id.desc()).limit(500)
    rows = db.execute(stmt).all()
    results: list[CustomerResponse] = []
    for customer, sub, plan_name in rows:
        base = CustomerResponse.model_validate(customer)
        results.append(
            base.model_copy(
                update={"active_subscription": _build_active_subscription_summary(sub, plan_name)}
            )
        )
    return results


def get_customer_detail(
    db: Session,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID,
) -> CustomerDetailResponse:
    """Return customer profile plus active subscription summary in one consistent query."""
    row = db.execute(
        select(Customer, Subscription, Plan.name)
        .outerjoin(
            Subscription,
            and_(
                Subscription.tenant_id == Customer.tenant_id,
                Subscription.customer_id == Customer.id,
                Subscription.status.in_(ACTIVE_SUBSCRIPTION_STATUSES),
            ),
        )
        .outerjoin(
            Plan,
            and_(
                Plan.tenant_id == Subscription.tenant_id,
                Plan.id == Subscription.plan_id,
            ),
        )
        .where(Customer.id == customer_id, Customer.tenant_id == tenant_id)
    ).first()
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found.",
        )

    customer, sub, plan_name = row
    active_sub = _build_active_subscription_summary(sub, plan_name)

    base = CustomerResponse.model_validate(customer)
    return CustomerDetailResponse(**base.model_dump(exclude={"active_subscription"}), active_subscription=active_sub)


def create_customer(
    db: Session,
    tenant_id: uuid.UUID,
    payload: CustomerCreateRequest,
) -> CustomerResponse:
    """Create an active student record (non-unique phone supports siblings)."""
    customer = Customer(
        tenant_id=tenant_id,
        full_name=payload.full_name,
        phone=payload.phone,
        guardian_name=payload.guardian_name,
        guardian_phone=payload.guardian_phone,
        status="active",
        notes=payload.notes,
    )
    db.add(customer)
    db.flush()
    db.refresh(customer)
    return CustomerResponse.model_validate(customer)


def update_customer(
    db: Session,
    tenant_id: uuid.UUID,
    customer_id: uuid.UUID,
    payload: CustomerUpdateRequest,
) -> CustomerResponse:
    """Update student fields; deactivating automatically cancels any active subscription."""
    customer = db.scalars(
        select(Customer)
        .where(Customer.id == customer_id, Customer.tenant_id == tenant_id)
        .with_for_update()
    ).one_or_none()
    if customer is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Customer not found.",
        )

    updates = payload.model_dump(exclude_unset=True)
    cancellation_reason = updates.pop("cancellation_reason", None)
    prev_status = customer.status
    next_status = updates.get("status", prev_status)

    changed = False
    for field, value in updates.items():
        if getattr(customer, field) != value:
            setattr(customer, field, value)
            changed = True

    if prev_status == "active" and next_status == "inactive":
        active_subs = db.scalars(
            select(Subscription)
            .where(
                Subscription.tenant_id == tenant_id,
                Subscription.customer_id == customer_id,
                Subscription.status.in_(ACTIVE_SUBSCRIPTION_STATUSES),
            )
            .with_for_update()
        ).all()
        now = datetime.now(UTC)
        for sub in active_subs:
            sub.status = "cancelled"
            sub.cancelled_at = now
            sub.cancellation_reason = cancellation_reason or "Student marked inactive"
            changed = True

    if changed:
        db.flush()
        db.refresh(customer)

    return CustomerResponse.model_validate(customer)
