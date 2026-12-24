import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from app.core.database import get_session_factory, set_tenant_context
from app.main import app
from app.modules.auth.schemas import LoginRequest, RegisterRequest


def _require_live_postgres() -> None:
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 with a migrated PostgreSQL database to run auth API tests.")


def test_register_validation_rejects_bad_email_timezone_and_phone() -> None:
    client = TestClient(app)

    bad_email = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": "Bright Academy",
            "email": "not-an-email",
            "password": "Password123!",
        },
    )
    assert bad_email.status_code == 422

    bad_tz = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": "Bright Academy",
            "email": "owner@example.com",
            "password": "Password123!",
            "timezone": "Mars/Olympus_Mons",
        },
    )
    assert bad_tz.status_code == 422

    bad_phone = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": "Bright Academy",
            "email": "owner@example.com",
            "password": "Password123!",
            "owner_whatsapp_number": "12",
        },
    )
    assert bad_phone.status_code == 422


def test_register_and_login_schema_validators() -> None:
    req = RegisterRequest(
        business_name="Bright Academy",
        email="owner@example.com",
        password="Password123!",
    )
    assert req.timezone == "Asia/Karachi"
    assert "reject_null_required_fields" not in RegisterRequest.__pydantic_decorators__.model_validators

    with pytest.raises(ValueError, match="72 bytes"):
        LoginRequest(email="owner@example.com", password="é" * 40)


def test_workspace_patch_rejects_null_and_out_of_range_grace_without_db() -> None:
    from app.core.security import create_access_token

    client = TestClient(app)
    token = create_access_token(user_id=uuid.uuid4(), tenant_id=uuid.uuid4())

    null_resp = client.patch(
        "/api/v1/workspace",
        headers={"Authorization": f"Bearer {token}"},
        json={"timezone": None},
    )
    assert null_resp.status_code == 422

    bad_grace = client.patch(
        "/api/v1/workspace",
        headers={"Authorization": f"Bearer {token}"},
        json={"grace_period_days": 29},
    )
    assert bad_grace.status_code == 422

    non_owner_token = create_access_token(
        user_id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        role="staff",
    )
    assert (
        client.get(
            "/api/v1/workspace",
            headers={"Authorization": f"Bearer {non_owner_token}"},
        ).status_code
        == 403
    )


@pytest.mark.integration
def test_register_login_me_and_workspace_roundtrip() -> None:
    _require_live_postgres()
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    email = f"owner-{suffix}@example.com"
    second_email = f"owner2-{suffix}@example.com"
    password = "StrongPassword123!"
    wa_digits = f"92300{int(suffix, 16) % 10_000_000:07d}"
    wa_local = f"0{wa_digits[2:]}"

    # 1. Register new owner
    reg_resp = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Test Academy {suffix}",
            "email": f"  OWNER-{suffix}@example.com ",
            "password": password,
            "owner_whatsapp_number": wa_local,
        },
    )
    assert reg_resp.status_code == 201, reg_resp.text
    reg_data = reg_resp.json()
    assert reg_data["user"]["email"] == email
    assert reg_data["workspace"]["owner_whatsapp_number"] == wa_digits
    assert reg_data["workspace"]["grace_period_days"] == 5
    assert reg_data["workspace"]["is_active"] is True
    token = reg_data["access_token"]

    # 2. Duplicate email returns 409 Conflict
    dup_resp = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": "Another Academy",
            "email": email,
            "password": password,
        },
    )
    assert dup_resp.status_code == 409

    # 3. Duplicate WhatsApp number returns 409 Conflict on register
    dup_wa_reg = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Test Academy DupWA {suffix}",
            "email": f"dupwa-{suffix}@example.com",
            "password": password,
            "owner_whatsapp_number": wa_digits,
        },
    )
    assert dup_wa_reg.status_code == 409

    # 4. Wrong password & unknown email both return 401
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "WrongPassword!"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": f"missing-{suffix}@example.com", "password": password},
        ).status_code
        == 401
    )

    # 5. Valid login & /auth/me rehydration
    login_resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert login_resp.status_code == 200
    login_token = login_resp.json()["access_token"]

    assert client.get("/api/v1/auth/me").status_code == 401
    me_resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {login_token}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["user"]["email"] == email
    assert me_resp.json()["workspace"]["business_name"] == f"Test Academy {suffix}"

    # 6. Get & partial update workspace
    assert client.get("/api/v1/workspace").status_code == 401
    ws_get = client.get(
        "/api/v1/workspace",
        headers={"Authorization": f"Bearer {login_token}"},
    )
    assert ws_get.status_code == 200

    new_wa = f"97150{int(suffix, 16) % 10_000_000:07d}"
    ws_patch = client.patch(
        "/api/v1/workspace",
        headers={"Authorization": f"Bearer {token}"},
        json={
            "timezone": "Asia/Dubai",
            "owner_whatsapp_number": f"+{new_wa}",
            "grace_period_days": 7,
        },
    )
    assert ws_patch.status_code == 200, ws_patch.text
    updated = ws_patch.json()
    assert updated["business_name"] == f"Test Academy {suffix}"
    assert updated["timezone"] == "Asia/Dubai"
    assert updated["owner_whatsapp_number"] == new_wa
    assert updated["grace_period_days"] == 7

    # 7. Second tenant cannot claim the same WhatsApp number via PATCH /workspace
    second_reg = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Test Academy Two {suffix}",
            "email": second_email,
            "password": password,
        },
    )
    assert second_reg.status_code == 201
    second_token = second_reg.json()["access_token"]
    conflict_patch = client.patch(
        "/api/v1/workspace",
        headers={"Authorization": f"Bearer {second_token}"},
        json={"owner_whatsapp_number": new_wa},
    )
    assert conflict_patch.status_code == 409

    # 8. Invalid timezone rejected on PATCH
    bad_patch = client.patch(
        "/api/v1/workspace",
        headers={"Authorization": f"Bearer {token}"},
        json={"timezone": "Invalid/Zone"},
    )
    assert bad_patch.status_code == 422

    # 9. Deactivated tenant (is_active=false) is immediately blocked (403) across auth, plans, and customers
    tenant_id = uuid.UUID(reg_data["workspace"]["id"])
    db = get_session_factory()()
    try:
        set_tenant_context(db, tenant_id)
        db.execute(
            text("UPDATE tenants SET is_active = false WHERE id = :tid"),
            {"tid": tenant_id},
        )
        db.commit()
    finally:
        db.close()

    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        ).status_code
        == 403
    )
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert client.get("/api/v1/plans", headers={"Authorization": f"Bearer {token}"}).status_code == 403
    assert client.get("/api/v1/customers", headers={"Authorization": f"Bearer {token}"}).status_code == 403
