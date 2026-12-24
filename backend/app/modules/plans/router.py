import uuid

from fastapi import APIRouter, status

from app.core.database import TenantDbDep
from app.core.security import CurrentUserDep
from app.modules.plans import service
from app.modules.plans.schemas import PlanCreateRequest, PlanResponse, PlanUpdateRequest

router = APIRouter(prefix="/api/v1/plans", tags=["plans"])


@router.get("", response_model=list[PlanResponse])
def list_plans(
    current_user: CurrentUserDep,
    db: TenantDbDep,
    include_archived: bool = False,
) -> list[PlanResponse]:
    return service.list_plans(db, current_user.tenant_id, include_archived=include_archived)


@router.post("", response_model=PlanResponse, status_code=status.HTTP_201_CREATED)
def create_plan(
    payload: PlanCreateRequest,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> PlanResponse:
    return service.create_plan(db, current_user.tenant_id, payload)


@router.patch("/{plan_id}", response_model=PlanResponse)
def update_plan(
    plan_id: uuid.UUID,
    payload: PlanUpdateRequest,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> PlanResponse:
    return service.update_plan(db, current_user.tenant_id, plan_id, payload)
