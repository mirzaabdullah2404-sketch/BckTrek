from fastapi import APIRouter, status

from app.core.database import DbDep, TenantDbDep
from app.core.security import CurrentUserDep
from app.modules.auth import service
from app.modules.auth.schemas import (
    AuthResponse,
    LoginRequest,
    MeResponse,
    RegisterRequest,
    WorkspaceResponse,
    WorkspaceUpdateRequest,
)

auth_router = APIRouter(prefix="/api/v1/auth", tags=["auth"])
workspace_router = APIRouter(prefix="/api/v1/workspace", tags=["workspace"])


@auth_router.post(
    "/register",
    response_model=AuthResponse,
    status_code=status.HTTP_201_CREATED,
)
def register(payload: RegisterRequest, db: DbDep) -> AuthResponse:
    return service.register_owner(db, payload)


@auth_router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: DbDep) -> AuthResponse:
    return service.login_owner(db, payload)


@auth_router.get("/me", response_model=MeResponse)
def me(current_user: CurrentUserDep, db: TenantDbDep) -> MeResponse:
    return service.get_me(db, current_user.sub, current_user.tenant_id)


@workspace_router.get("", response_model=WorkspaceResponse)
def get_workspace(current_user: CurrentUserDep, db: TenantDbDep) -> WorkspaceResponse:
    return service.get_workspace(db, current_user.tenant_id)


@workspace_router.patch("", response_model=WorkspaceResponse)
def update_workspace(
    payload: WorkspaceUpdateRequest,
    current_user: CurrentUserDep,
    db: TenantDbDep,
) -> WorkspaceResponse:
    return service.update_workspace(db, current_user.tenant_id, payload)
