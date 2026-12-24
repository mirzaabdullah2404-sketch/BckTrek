import uuid

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import is_unique_violation
from app.modules.plans.models import Plan
from app.modules.plans.schemas import PlanCreateRequest, PlanResponse, PlanUpdateRequest


def _raise_on_duplicate_plan_name(exc: IntegrityError) -> None:
    if is_unique_violation(exc, "uq_plans_tenant_active_name"):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An active plan with this name already exists.",
        ) from exc


def list_plans(
    db: Session,
    tenant_id: uuid.UUID,
    include_archived: bool = False,
) -> list[PlanResponse]:
    """List tenant plans using dual-layer tenant scoping."""
    stmt = select(Plan).where(Plan.tenant_id == tenant_id)
    if not include_archived:
        stmt = stmt.where(Plan.is_active.is_(True))
    stmt = stmt.order_by(Plan.is_active.desc(), Plan.created_at.desc()).limit(200)
    plans = db.scalars(stmt).all()
    return [PlanResponse.model_validate(plan) for plan in plans]


def create_plan(db: Session, tenant_id: uuid.UUID, payload: PlanCreateRequest) -> PlanResponse:
    """Create a reusable plan template scoped to the authenticated tenant."""
    plan = Plan(
        tenant_id=tenant_id,
        name=payload.name,
        default_price=payload.default_price,
        billing_cycle_days=payload.billing_cycle_days,
        is_active=True,
    )
    try:
        with db.begin_nested():
            db.add(plan)
            db.flush()
    except IntegrityError as exc:
        if plan in db:
            db.expunge(plan)
        _raise_on_duplicate_plan_name(exc)
        raise

    db.refresh(plan)
    return PlanResponse.model_validate(plan)


def update_plan(
    db: Session,
    tenant_id: uuid.UUID,
    plan_id: uuid.UUID,
    payload: PlanUpdateRequest,
) -> PlanResponse:
    """Update plan details or archive status without mutating existing subscriptions."""
    plan = db.scalars(
        select(Plan)
        .where(Plan.id == plan_id, Plan.tenant_id == tenant_id)
        .with_for_update()
    ).one_or_none()
    if plan is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Plan not found.",
        )

    updates = payload.model_dump(exclude_unset=True)
    if updates:
        for field, value in updates.items():
            setattr(plan, field, value)

        try:
            with db.begin_nested():
                db.flush()
        except IntegrityError as exc:
            _raise_on_duplicate_plan_name(exc)
            raise

        db.refresh(plan)
    return PlanResponse.model_validate(plan)
