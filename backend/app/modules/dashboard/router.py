from typing import Annotated

from fastapi import APIRouter, Query

from app.core.database import TenantDbDep
from app.core.security import CurrentUserDep
from app.modules.dashboard import service
from app.modules.dashboard.schemas import (
    DashboardStudentRow,
    DashboardSummaryResponse,
    DashboardTab,
)

router = APIRouter(prefix="/api/v1/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummaryResponse)
def get_dashboard_summary(
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> DashboardSummaryResponse:
    return service.get_dashboard_summary(db, current_user.tenant_id)


@router.get("/students", response_model=list[DashboardStudentRow])
def list_dashboard_students(
    current_user: CurrentUserDep,
    db: TenantDbDep,
    tab: Annotated[DashboardTab, Query()] = "all",
) -> list[DashboardStudentRow]:
    return service.list_dashboard_students(db, current_user.tenant_id, tab=tab)
