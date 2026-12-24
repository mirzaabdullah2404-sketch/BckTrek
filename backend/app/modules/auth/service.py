import uuid

from fastapi import HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.database import get_pg_constraint_name, set_tenant_context
from app.core.security import create_access_token, hash_password, verify_password
from app.modules.auth.models import Tenant, User
from app.modules.auth.schemas import (
    AuthResponse,
    LoginRequest,
    MeResponse,
    RegisterRequest,
    UserResponse,
    WorkspaceResponse,
    WorkspaceUpdateRequest,
)

# Pre-computed once so unknown-email login paths incur identical bcrypt latency.
_DUMMY_PASSWORD_HASH = hash_password("constant-time-login-guard-secret")


def _raise_on_known_unique_conflict(exc: IntegrityError) -> None:
    sqlstate, constraint = get_pg_constraint_name(exc)
    if sqlstate == "23505":
        if constraint == "users_email_key":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An account with this email already exists.",
            ) from exc
        if constraint == "uq_tenants_owner_whatsapp_number":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This WhatsApp number is already linked to another workspace.",
            ) from exc
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A conflicting record already exists.",
        ) from exc


def _ensure_active_tenant(tenant: Tenant | None) -> Tenant:
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Workspace not found.",
        )
    if not tenant.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This workspace is inactive.",
        )
    return tenant


def register_owner(db: Session, payload: RegisterRequest) -> AuthResponse:
    """Create a new tenant workspace and its owner user, returning a signed JWT."""
    password_hash = hash_password(payload.password)

    try:
        row = db.execute(
            text(
                """
                SELECT tenant_id, user_id, role
                FROM auth_register_tenant_owner(
                    :business_name,
                    :email,
                    :password_hash,
                    :currency,
                    :timezone,
                    :owner_whatsapp_number
                )
                """
            ),
            {
                "business_name": payload.business_name,
                "email": payload.email,
                "password_hash": password_hash,
                "currency": payload.currency,
                "timezone": payload.timezone,
                "owner_whatsapp_number": payload.owner_whatsapp_number,
            },
        ).mappings().one()
    except IntegrityError as exc:
        db.rollback()
        _raise_on_known_unique_conflict(exc)
        raise

    tenant_id: uuid.UUID = row["tenant_id"]
    user_id: uuid.UUID = row["user_id"]
    role: str = row["role"]

    set_tenant_context(db, tenant_id)
    tenant = db.get(Tenant, tenant_id)
    if tenant is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed to load newly created workspace.",
        )

    token = create_access_token(user_id=user_id, tenant_id=tenant_id, role=role)
    return AuthResponse(
        access_token=token,
        user=UserResponse(id=user_id, tenant_id=tenant_id, email=payload.email, role=role),
        workspace=WorkspaceResponse.model_validate(tenant),
    )


def login_owner(db: Session, payload: LoginRequest) -> AuthResponse:
    """Verify owner credentials without holding a DB connection during bcrypt verification."""
    row = db.execute(
        text(
            """
            SELECT user_id, tenant_id, email, password_hash, role
            FROM auth_get_user_by_email(:email)
            """
        ),
        {"email": payload.email},
    ).mappings().first()
    # End the lookup transaction before CPU-bound bcrypt runs so the DB connection returns to the pool.
    db.commit()

    if row is None:
        verify_password(payload.password, _DUMMY_PASSWORD_HASH)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not verify_password(payload.password, row["password_hash"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    tenant_id: uuid.UUID = row["tenant_id"]
    user_id: uuid.UUID = row["user_id"]
    role: str = row["role"]

    set_tenant_context(db, tenant_id)
    tenant = _ensure_active_tenant(db.get(Tenant, tenant_id))

    token = create_access_token(user_id=user_id, tenant_id=tenant_id, role=role)
    return AuthResponse(
        access_token=token,
        user=UserResponse(id=user_id, tenant_id=tenant_id, email=row["email"], role=role),
        workspace=WorkspaceResponse.model_validate(tenant),
    )


def get_me(db: Session, user_id: uuid.UUID, tenant_id: uuid.UUID) -> MeResponse:
    """Rehydrate authenticated user and active workspace under tenant RLS."""
    user = db.get(User, user_id)
    tenant = db.get(Tenant, tenant_id)
    if user is None or tenant is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session account no longer exists.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    _ensure_active_tenant(tenant)
    return MeResponse(
        user=UserResponse.model_validate(user),
        workspace=WorkspaceResponse.model_validate(tenant),
    )


def get_workspace(db: Session, tenant_id: uuid.UUID) -> WorkspaceResponse:
    """Return the authenticated tenant's workspace settings."""
    tenant = _ensure_active_tenant(db.get(Tenant, tenant_id))
    return WorkspaceResponse.model_validate(tenant)


def update_workspace(
    db: Session,
    tenant_id: uuid.UUID,
    payload: WorkspaceUpdateRequest,
) -> WorkspaceResponse:
    """Update only explicitly provided workspace settings fields."""
    tenant = _ensure_active_tenant(db.get(Tenant, tenant_id))

    updates = payload.model_dump(exclude_unset=True)
    if updates:
        for field, value in updates.items():
            setattr(tenant, field, value)

        try:
            db.flush()
        except IntegrityError as exc:
            db.rollback()
            _raise_on_known_unique_conflict(exc)
            raise

        db.refresh(tenant)
    return WorkspaceResponse.model_validate(tenant)
