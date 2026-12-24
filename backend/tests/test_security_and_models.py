from datetime import timedelta
import uuid

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
import pytest

from app.core.database import Base
import app.core.models  # noqa: F401
from app.core.security import (
    CurrentUserDep,
    create_access_token,
    decode_access_token,
    hash_password,
    normalize_phone,
    verify_password,
)


def test_password_hashing_and_verification() -> None:
    hashed = hash_password("StrongPass123!")
    assert hashed != "StrongPass123!"
    assert verify_password("StrongPass123!", hashed) is True
    assert verify_password("WrongPass", hashed) is False
    assert verify_password("", hashed) is False


def test_password_over_72_bytes_rejected() -> None:
    with pytest.raises(ValueError, match="72 bytes"):
        hash_password("a" * 73)


def test_jwt_create_and_decode_roundtrip() -> None:
    user_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    token = create_access_token(user_id=user_id, tenant_id=tenant_id, role="owner")

    payload = decode_access_token(token)
    assert payload.sub == user_id
    assert payload.tenant_id == tenant_id
    assert payload.role == "owner"


def test_expired_jwt_raises_401() -> None:
    from fastapi import HTTPException

    token = create_access_token(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        expires_delta=timedelta(seconds=-5),
    )
    with pytest.raises(HTTPException) as exc:
        decode_access_token(token)
    assert exc.value.status_code == 401


def test_protected_endpoint_requires_valid_bearer_token() -> None:
    app = FastAPI()

    @app.get("/me")
    def me(current_user: CurrentUserDep) -> dict[str, str]:
        return {"tenant_id": str(current_user.tenant_id)}

    client = TestClient(app)
    assert client.get("/me").status_code == 401
    assert client.get("/me", headers={"Authorization": "Bearer invalid"}).status_code == 401

    tenant_id = uuid.uuid4()
    token = create_access_token(user_id=uuid.uuid4(), tenant_id=tenant_id)
    resp = client.get("/me", headers={"Authorization": f"Bearer {token}"})
    assert resp.status_code == 200
    assert resp.json() == {"tenant_id": str(tenant_id)}


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+92 300-1234567", "923001234567"),
        ("03001234567", "923001234567"),
        ("0092 300 1234567", "923001234567"),
        ("923001234567", "923001234567"),
        ("07911123456", "07911123456"),
    ],
)
def test_normalize_phone_variants(raw: str, expected: str) -> None:
    assert normalize_phone(raw) == expected


@pytest.mark.parametrize("bad_phone", ["", "123", "abc", "1" * 16])
def test_normalize_phone_rejects_invalid(bad_phone: str) -> None:
    with pytest.raises(ValueError):
        normalize_phone(bad_phone)


def test_all_six_tables_and_critical_indexes_registered() -> None:
    expected_tables = {
        "tenants",
        "users",
        "auth_action_tokens",
        "plans",
        "customers",
        "subscriptions",
        "payments",
        "automation_pending_prompts",
        "reminder_logs",
    }
    assert expected_tables.issubset(Base.metadata.tables.keys())

    customers_indexes = {idx.name: idx for idx in Base.metadata.tables["customers"].indexes}
    assert customers_indexes["ix_customers_tenant_phone"].unique is False
    assert customers_indexes["ix_customers_tenant_guardian_phone"].unique is False

    sub_indexes = {idx.name: idx for idx in Base.metadata.tables["subscriptions"].indexes}
    assert sub_indexes["uq_subscriptions_one_active_per_customer"].unique is True

    pay_indexes = {idx.name: idx for idx in Base.metadata.tables["payments"].indexes}
    assert pay_indexes["uq_payments_tenant_idempotency_key"].unique is True

    prompt_indexes = {
        idx.name: idx for idx in Base.metadata.tables["automation_pending_prompts"].indexes
    }
    assert prompt_indexes["ix_automation_pending_prompts_active"].unique is True


def test_production_config_security_headers_and_docs_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.config import Settings, get_settings
    from app.main import create_app
    from app.modules.auth.schemas import LoginRequest

    # Development placeholder secrets must fail outside development
    with pytest.raises(ValueError, match="JWT_SECRET"):
        Settings(
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg://app:pass@localhost:5432/db",
            JWT_SECRET="dev-only-change-this-to-a-32-plus-char-random-secret",
        )
    with pytest.raises(ValueError, match="AUTOMATION_SECRET"):
        Settings(
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg://app:pass@localhost:5432/db",
            JWT_SECRET="a" * 32,
            AUTOMATION_SECRET="dev-only-change-this-automation-secret",
        )

    # Overlong or control-character emails rejected
    with pytest.raises(ValueError):
        LoginRequest(email=f"{'a' * 250}@example.com", password="Password123!")

    base_settings = get_settings()
    prod_settings = base_settings.model_copy(update={"APP_ENV": "production"})
    monkeypatch.setattr("app.main.get_settings", lambda: prod_settings)
    prod_app = create_app()
    client = TestClient(prod_app)

    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404

    api_resp = client.get("/api/v1/plans")
    assert api_resp.status_code == 401
    assert api_resp.headers["X-Content-Type-Options"] == "nosniff"
    assert api_resp.headers["X-Frame-Options"] == "DENY"
    assert api_resp.headers["Referrer-Policy"] == "strict-origin-when-cross-origin"
    assert api_resp.headers["Cache-Control"] == "no-store"
