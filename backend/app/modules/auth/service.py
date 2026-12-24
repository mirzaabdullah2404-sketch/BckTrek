from datetime import datetime, timedelta, timezone
import hashlib
import secrets
import uuid

from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_pg_constraint_name, set_tenant_context
from app.core.mailer import (
    build_frontend_link,
    send_password_reset_email,
    send_verification_email,
)
from app.core.security import create_access_token, hash_password, verify_password
from app.modules.auth.models import Tenant, User
from app.modules.auth.schemas import (
    AuthResponse,
    ForgotPasswordRequest,
    LoginRequest,
    MeResponse,
    MessageResponse,
    RegisterRequest,
    ResendVerificationRequest,
    ResetPasswordRequest,
    UserResponse,
    VerifyEmailRequest,
    VerifyEmailResponse,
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


def _generate_action_token() -> str:
    return secrets.token_urlsafe(32)


def _hash_action_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _dispatch_email(
    background_tasks: BackgroundTasks | None,
    sender,
    *args,
) -> None:
    if background_tasks is not None:
        background_tasks.add_task(sender, *args)
    else:
        sender(*args)


def _issue_action_token(
    db: Session,
    *,
    email: str,
    purpose: str,
    expires_delta: timedelta,
) -> tuple[str | None, str | None, bool]:
    raw_token = _generate_action_token()
    token_hash = _hash_action_token(raw_token)
    expires_at = datetime.now(timezone.utc) + expires_delta
    row = db.execute(
        text(
            """
            SELECT user_id, tenant_id, email, already_verified
            FROM auth_create_action_token(:email, :purpose, :token_hash, :expires_at)
            """
        ),
        {
            "email": email,
            "purpose": purpose,
            "token_hash": token_hash,
            "expires_at": expires_at,
        },
    ).mappings().first()
    if row is None:
        return None, None, False
    return row["email"], raw_token, bool(row["already_verified"])


def register_owner(
    db: Session,
    payload: RegisterRequest,
    background_tasks: BackgroundTasks | None = None,
) -> AuthResponse:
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

    settings = get_settings()
    issued_email, raw_verify_token, already_verified = _issue_action_token(
        db,
        email=payload.email,
        purpose="email_verify",
        expires_delta=timedelta(hours=settings.EMAIL_VERIFICATION_EXPIRE_HOURS),
    )
    if issued_email and raw_verify_token and not already_verified:
        _dispatch_email(
            background_tasks,
            send_verification_email,
            issued_email,
            build_frontend_link("/verify-email", raw_verify_token),
        )

    token = create_access_token(user_id=user_id, tenant_id=tenant_id, role=role)
    return AuthResponse(
        access_token=token,
        user=UserResponse(
            id=user_id,
            tenant_id=tenant_id,
            email=payload.email,
            role=role,
            email_verified=False,
            email_verified_at=None,
        ),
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
    user = db.get(User, user_id)
    verified_at = user.email_verified_at if user is not None else None

    token = create_access_token(user_id=user_id, tenant_id=tenant_id, role=role)
    return AuthResponse(
        access_token=token,
        user=UserResponse(
            id=user_id,
            tenant_id=tenant_id,
            email=row["email"],
            role=role,
            email_verified=verified_at is not None,
            email_verified_at=verified_at,
        ),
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


def verify_email(db: Session, payload: VerifyEmailRequest) -> VerifyEmailResponse:
    """Validate and consume a one-time email verification token."""
    token_hash = _hash_action_token(payload.token)
    row = db.execute(
        text(
            """
            SELECT user_id, tenant_id, email, email_verified_at
            FROM auth_verify_email_token(:token_hash)
            """
        ),
        {"token_hash": token_hash},
    ).mappings().first()

    if row is None:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Verification link is invalid or has expired.",
        )

    db.commit()
    return VerifyEmailResponse(
        message="Email address verified successfully.",
        email_verified=True,
        email_verified_at=row["email_verified_at"],
    )


def resend_verification(
    db: Session,
    payload: ResendVerificationRequest,
    background_tasks: BackgroundTasks | None = None,
) -> MessageResponse:
    """Re-issue an email verification link without leaking whether an account exists."""
    settings = get_settings()
    issued_email, raw_token, already_verified = _issue_action_token(
        db,
        email=payload.email,
        purpose="email_verify",
        expires_delta=timedelta(hours=settings.EMAIL_VERIFICATION_EXPIRE_HOURS),
    )
    db.commit()

    if issued_email and raw_token and not already_verified:
        _dispatch_email(
            background_tasks,
            send_verification_email,
            issued_email,
            build_frontend_link("/verify-email", raw_token),
        )

    return MessageResponse(
        message="If your account is awaiting verification, a verification email has been sent."
    )


def forgot_password(
    db: Session,
    payload: ForgotPasswordRequest,
    background_tasks: BackgroundTasks | None = None,
) -> MessageResponse:
    """Issue a short-lived password reset email without leaking account existence."""
    settings = get_settings()
    issued_email, raw_token, _ = _issue_action_token(
        db,
        email=payload.email,
        purpose="password_reset",
        expires_delta=timedelta(minutes=settings.PASSWORD_RESET_EXPIRE_MINUTES),
    )
    db.commit()

    if issued_email and raw_token:
        _dispatch_email(
            background_tasks,
            send_password_reset_email,
            issued_email,
            build_frontend_link("/reset-password", raw_token),
        )

    return MessageResponse(
        message="If an account exists for that email, password reset instructions have been sent."
    )


def reset_password(db: Session, payload: ResetPasswordRequest) -> MessageResponse:
    """Consume a single-use password reset token and update password hash."""
    new_password_hash = hash_password(payload.new_password)
    token_hash = _hash_action_token(payload.token)
    row = db.execute(
        text(
            """
            SELECT user_id, tenant_id, email
            FROM auth_consume_password_reset_token(:token_hash, :new_password_hash)
            """
        ),
        {
            "token_hash": token_hash,
            "new_password_hash": new_password_hash,
        },
    ).mappings().first()

    if row is None:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password reset link is invalid or has expired.",
        )

    db.commit()
    return MessageResponse(message="Your password has been reset. You can now sign in.")
