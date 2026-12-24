from fastapi import APIRouter, BackgroundTasks, status

from app.core.database import DbDep, TenantDbDep
from app.core.security import CurrentUserDep
from app.modules.auth import service
from app.modules.auth.schemas import (
    AuthResponse,
    ForgotPasswordRequest,
    LoginRequest,
    MeResponse,
    MessageResponse,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    VerifyEmailRequest,
    VerifyEmailResponse,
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
def register(
    payload: RegisterRequest,
    db: DbDep,
    background_tasks: BackgroundTasks,
) -> AuthResponse:
    return service.register_owner(db, payload, background_tasks=background_tasks)


@auth_router.post("/login", response_model=AuthResponse)
def login(payload: LoginRequest, db: DbDep) -> AuthResponse:
    return service.login_owner(db, payload)


@auth_router.post("/verify-email", response_model=VerifyEmailResponse)
def verify_email(payload: VerifyEmailRequest, db: DbDep) -> VerifyEmailResponse:
    return service.verify_email(db, payload)


@auth_router.post("/resend-verification", response_model=MessageResponse)
def resend_verification(
    payload: ResendVerificationRequest,
    db: DbDep,
    background_tasks: BackgroundTasks,
) -> MessageResponse:
    return service.resend_verification(db, payload, background_tasks=background_tasks)


@auth_router.post("/forgot-password", response_model=MessageResponse)
def forgot_password(
    payload: ForgotPasswordRequest,
    db: DbDep,
    background_tasks: BackgroundTasks,
) -> MessageResponse:
    return service.forgot_password(db, payload, background_tasks=background_tasks)


@auth_router.post("/reset-password", response_model=MessageResponse)
def reset_password(payload: ResetPasswordRequest, db: DbDep) -> MessageResponse:
    return service.reset_password(db, payload)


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
