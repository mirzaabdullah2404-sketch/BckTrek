from typing import Annotated
import uuid

from fastapi import APIRouter, Body, status

from app.core.database import TenantDbDep
from app.core.security import CurrentUserDep
from app.modules.subscriptions import service
from app.modules.subscriptions.schemas import (
    ExitSummaryResponse,
    SubscriptionCancelRequest,
    SubscriptionCreateRequest,
    SubscriptionResponse,
    SubscriptionUpdateRequest,
)

router = APIRouter(prefix="/api/v1/subscriptions", tags=["subscriptions"])


@router.get("", response_model=list[SubscriptionResponse])
def list_subscriptions(
    current_user: CurrentUserDep,
    db: TenantDbDep,
    customer_id: uuid.UUID | None = None,
) -> list[SubscriptionResponse]:
    return service.list_subscriptions(db, current_user.tenant_id, customer_id=customer_id)


@router.post("", response_model=SubscriptionResponse, status_code=status.HTTP_201_CREATED)
def create_subscription(
    payload: SubscriptionCreateRequest,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> SubscriptionResponse:
    return service.create_subscription(db, current_user.tenant_id, payload)


@router.patch("/{subscription_id}", response_model=SubscriptionResponse)
def update_subscription(
    subscription_id: uuid.UUID,
    payload: SubscriptionUpdateRequest,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> SubscriptionResponse:
    return service.update_subscription(
        db, current_user.tenant_id, subscription_id, payload
    )


@router.get("/{subscription_id}/exit-summary", response_model=ExitSummaryResponse)
def get_exit_summary(
    subscription_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> ExitSummaryResponse:
    return service.get_exit_summary(db, current_user.tenant_id, subscription_id)


@router.post("/{subscription_id}/cancel", response_model=SubscriptionResponse)
def cancel_subscription(
    subscription_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: TenantDbDep,
    payload: Annotated[SubscriptionCancelRequest | None, Body()] = None,
) -> SubscriptionResponse:
    return service.cancel_subscription(
        db,
        current_user.tenant_id,
        subscription_id,
        payload or SubscriptionCancelRequest(),
    )
