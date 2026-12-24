import uuid

from fastapi import APIRouter, BackgroundTasks, Response, status

from app.core.database import TenantDbDep
from app.core.security import CurrentUserDep
from app.modules.payments import service
from app.modules.payments.schemas import (
    PaymentCreateRequest,
    PaymentRecordResult,
    SubscriptionPaymentsResponse,
)

router = APIRouter(prefix="/api/v1", tags=["payments"])


@router.post(
    "/payments",
    response_model=PaymentRecordResult,
    status_code=status.HTTP_201_CREATED,
)
def record_payment(
    payload: PaymentCreateRequest,
    response: Response,
    background_tasks: BackgroundTasks,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> PaymentRecordResult:
    result, created = service.record_payment(
        db,
        current_user.tenant_id,
        payload,
        source="web",
        background_tasks=background_tasks,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return result


@router.get(
    "/subscriptions/{subscription_id}/payments",
    response_model=SubscriptionPaymentsResponse,
)
def list_subscription_payments(
    subscription_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> SubscriptionPaymentsResponse:
    return service.list_subscription_payments(
        db,
        current_user.tenant_id,
        subscription_id,
    )
