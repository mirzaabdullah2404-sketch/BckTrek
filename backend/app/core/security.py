from datetime import UTC, datetime, timedelta
import re
from typing import Annotated
import uuid

import bcrypt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from pydantic import BaseModel

from app.core.config import get_settings

_bearer_scheme = HTTPBearer(auto_error=False)


class TokenPayload(BaseModel):
    """Decoded JWT claims required for tenant-scoped requests."""

    sub: uuid.UUID
    tenant_id: uuid.UUID
    role: str


def hash_password(password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    encoded = password.encode("utf-8")
    if not encoded or len(encoded) > 72:
        raise ValueError("Password must be between 1 and 72 bytes.")
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Verify a plaintext password against a stored bcrypt hash."""
    if not plain_password or not password_hash:
        return False
    encoded = plain_password.encode("utf-8")
    if len(encoded) > 72:
        return False
    try:
        return bcrypt.checkpw(encoded, password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(
    user_id: uuid.UUID,
    tenant_id: uuid.UUID,
    role: str = "owner",
    expires_delta: timedelta | None = None,
) -> str:
    """Create a signed HS256 JWT containing user_id, tenant_id, and role."""
    settings = get_settings()
    now = datetime.now(UTC)
    expire = now + (expires_delta or timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES))
    payload = {
        "sub": str(user_id),
        "tenant_id": str(tenant_id),
        "role": role,
        "iat": int(now.timestamp()),
        "exp": int(expire.timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> TokenPayload:
    """Decode and validate a JWT access token."""
    settings = get_settings()
    try:
        raw = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["sub", "tenant_id", "role", "exp"]},
        )
        return TokenPayload(
            sub=uuid.UUID(raw["sub"]),
            tenant_id=uuid.UUID(raw["tenant_id"]),
            role=str(raw["role"]),
        )
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication token.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def get_current_user(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer_scheme)],
) -> TokenPayload:
    """Extract and verify the authenticated owner from the Authorization Bearer header."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication credentials were not provided.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    payload = decode_access_token(credentials.credentials)
    if payload.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Insufficient permissions for this workspace.",
        )
    return payload


CurrentUserDep = Annotated[TokenPayload, Depends(get_current_user)]


def normalize_phone(raw_phone: str, default_country_code: str = "92") -> str:
    """Normalize phone numbers to digits-only format (local PK 03XXXXXXXXX -> 923XXXXXXXXX)."""
    digits = re.sub(r"\D", "", raw_phone or "")
    if digits.startswith("00"):
        digits = digits[2:]
    if digits.startswith("03") and len(digits) == 11 and default_country_code == "92":
        digits = f"{default_country_code}{digits[1:]}"
    if len(digits) < 7 or len(digits) > 15:
        raise ValueError("Phone number must contain between 7 and 15 digits.")
    return digits


def normalize_optional_phone(raw_phone: str | None, default_country_code: str = "92") -> str | None:
    """Normalize optional phone numbers, treating None or blank strings as None."""
    if raw_phone is None:
        return None
    stripped = raw_phone.strip()
    if not stripped:
        return None
    return normalize_phone(stripped, default_country_code=default_country_code)
