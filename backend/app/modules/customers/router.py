from typing import Annotated, Literal
import uuid

from fastapi import APIRouter, Query, status

from app.core.database import TenantDbDep
from app.core.security import CurrentUserDep
from app.modules.customers import service
from app.modules.customers.schemas import (
    CustomerCreateRequest,
    CustomerDetailResponse,
    CustomerResponse,
    CustomerUpdateRequest,
)

router = APIRouter(prefix="/api/v1/customers", tags=["customers"])


@router.get("", response_model=list[CustomerResponse])
def list_customers(
    current_user: CurrentUserDep,
    db: TenantDbDep,
    status_filter: Annotated[
        Literal["active", "inactive", "all"],
        Query(alias="status"),
    ] = "active",
    q: Annotated[str | None, Query(max_length=120)] = None,
) -> list[CustomerResponse]:
    return service.list_customers(
        db,
        current_user.tenant_id,
        status_filter=status_filter,
        q=q,
    )


@router.get("/{customer_id}", response_model=CustomerDetailResponse)
def get_customer(
    customer_id: uuid.UUID,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> CustomerDetailResponse:
    return service.get_customer_detail(db, current_user.tenant_id, customer_id)


@router.post("", response_model=CustomerResponse, status_code=status.HTTP_201_CREATED)
def create_customer(
    payload: CustomerCreateRequest,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> CustomerResponse:
    return service.create_customer(db, current_user.tenant_id, payload)


@router.patch("/{customer_id}", response_model=CustomerResponse)
def update_customer(
    customer_id: uuid.UUID,
    payload: CustomerUpdateRequest,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> CustomerResponse:
    return service.update_customer(db, current_user.tenant_id, customer_id, payload)
