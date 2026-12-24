from datetime import UTC, datetime
from decimal import Decimal
import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from app.core.database import get_session_factory, set_tenant_context
from app.core.security import create_access_token
from app.main import app
from app.modules.plans.schemas import PlanResponse


def _require_live_postgres() -> None:
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 with a migrated PostgreSQL database to run plans API tests.")


def test_plans_endpoints_require_auth_and_forbid_delete() -> None:
    client = TestClient(app)
    plan_id = uuid.uuid4()

    assert client.get("/api/v1/plans").status_code == 401
    assert client.post("/api/v1/plans", json={"name": "Math", "default_price": "5000.00"}).status_code == 401
    assert client.patch(f"/api/v1/plans/{plan_id}", json={"name": "Physics"}).status_code == 401
    assert client.delete(f"/api/v1/plans/{plan_id}").status_code == 405


def test_plan_validation_without_db() -> None:
    client = TestClient(app)
    token = create_access_token(user_id=uuid.uuid4(), tenant_id=uuid.uuid4())
    headers = {"Authorization": f"Bearer {token}"}

    # Negative price, 11-integer-digit overflow, non-30 cycle, blank name, >2 decimals -> 422
    assert (
        client.post(
            "/api/v1/plans",
            headers=headers,
            json={"name": "Math", "default_price": "-100.00"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/plans",
            headers=headers,
            json={"name": "Math", "default_price": "99999999999"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/plans",
            headers=headers,
            json={"name": "   ", "default_price": "5000.00"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/plans",
            headers=headers,
            json={"name": "Math", "default_price": "5000.00", "billing_cycle_days": 15},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/plans",
            headers=headers,
            json={"name": "Math", "default_price": "5000.123"},
        ).status_code
        == 422
    )

    # Explicit null or overflow in PATCH returns 422
    plan_id = uuid.uuid4()
    for field in ("name", "default_price", "is_active"):
        resp = client.patch(
            f"/api/v1/plans/{plan_id}",
            headers=headers,
            json={field: None},
        )
        assert resp.status_code == 422

    assert (
        client.patch(
            f"/api/v1/plans/{plan_id}",
            headers=headers,
            json={"default_price": "99999999999"},
        ).status_code
        == 422
    )


def test_plan_response_serializes_price_as_fixed_two_decimals() -> None:
    resp = PlanResponse(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        name="Monthly Tuition",
        default_price=Decimal("5000"),
        billing_cycle_days=30,
        is_active=True,
        created_at=datetime.now(UTC),
    )
    dumped = resp.model_dump(mode="json")
    assert dumped["default_price"] == "5000.00"


@pytest.mark.integration
def test_plans_crud_archive_rls_and_subscription_price_isolation() -> None:
    _require_live_postgres()
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    password = "StrongPassword123!"

    reg_a = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Plans Academy A {suffix}",
            "email": f"plans-a-{suffix}@example.com",
            "password": password,
        },
    )
    assert reg_a.status_code == 201, reg_a.text
    token_a = reg_a.json()["access_token"]
    tenant_a = uuid.UUID(reg_a.json()["workspace"]["id"])
    headers_a = {"Authorization": f"Bearer {token_a}"}

    reg_b = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Plans Academy B {suffix}",
            "email": f"plans-b-{suffix}@example.com",
            "password": password,
        },
    )
    assert reg_b.status_code == 201, reg_b.text
    headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}

    # 1. Create plans (including valid 0.00 scholarship plan)
    p1_resp = client.post(
        "/api/v1/plans",
        headers=headers_a,
        json={"name": "  O-Level Math  ", "default_price": "5000.00"},
    )
    assert p1_resp.status_code == 201, p1_resp.text
    p1 = p1_resp.json()
    assert p1["name"] == "O-Level Math"
    assert p1["default_price"] == "5000.00"
    assert p1["billing_cycle_days"] == 30
    assert p1["is_active"] is True

    p2_resp = client.post(
        "/api/v1/plans",
        headers=headers_a,
        json={"name": "A-Level Physics", "default_price": 6500},
    )
    assert p2_resp.status_code == 201
    p2 = p2_resp.json()
    assert p2["default_price"] == "6500.00"

    p_free = client.post(
        "/api/v1/plans",
        headers=headers_a,
        json={"name": "Scholarship", "default_price": "0.00"},
    )
    assert p_free.status_code == 201
    assert p_free.json()["default_price"] == "0.00"

    # Duplicate active plan name (case-insensitive) returns 409 Conflict
    dup_plan = client.post(
        "/api/v1/plans",
        headers=headers_a,
        json={"name": "o-level math", "default_price": "5200.00"},
    )
    assert dup_plan.status_code == 409

    # 2. List active plans
    active_list = client.get("/api/v1/plans", headers=headers_a)
    assert active_list.status_code == 200
    assert {item["id"] for item in active_list.json()} == {
        p1["id"],
        p2["id"],
        p_free.json()["id"],
    }

    # 3. Archive plan 2 -> hidden from default list, visible with include_archived=true
    arch_resp = client.patch(
        f"/api/v1/plans/{p2['id']}",
        headers=headers_a,
        json={"is_active": False},
    )
    assert arch_resp.status_code == 200
    assert arch_resp.json()["is_active"] is False

    active_after_archive = client.get("/api/v1/plans", headers=headers_a).json()
    assert {item["id"] for item in active_after_archive} == {p1["id"], p_free.json()["id"]}

    all_plans = client.get("/api/v1/plans?include_archived=true", headers=headers_a).json()
    assert {item["id"] for item in all_plans} == {p1["id"], p2["id"], p_free.json()["id"]}

    # 4. Restore plan 2
    restore_resp = client.patch(
        f"/api/v1/plans/{p2['id']}",
        headers=headers_a,
        json={"is_active": True},
    )
    assert restore_resp.status_code == 200
    assert restore_resp.json()["is_active"] is True

    # Missing plan UUID in same tenant returns 404
    assert (
        client.patch(
            f"/api/v1/plans/{uuid.uuid4()}",
            headers=headers_a,
            json={"name": "Missing"},
        ).status_code
        == 404
    )

    # 5. Editing plan default_price leaves existing subscription agreed_price untouched
    db = get_session_factory()()
    try:
        set_tenant_context(db, tenant_a)
        customer_id = db.execute(
            text(
                "INSERT INTO customers (tenant_id, full_name, phone) "
                "VALUES (:tid, 'Zainab Ali', '923001112233') RETURNING id"
            ),
            {"tid": tenant_a},
        ).scalar_one()
        sub_id = db.execute(
            text(
                "INSERT INTO subscriptions (tenant_id, customer_id, plan_id, agreed_price, discount_note) "
                "VALUES (:tid, :cid, :pid, 4000.00, 'Sibling discount') RETURNING id"
            ),
            {"tid": tenant_a, "cid": customer_id, "pid": uuid.UUID(p1["id"])},
        ).scalar_one()
        db.commit()
    finally:
        db.close()

    edit_resp = client.patch(
        f"/api/v1/plans/{p1['id']}",
        headers=headers_a,
        json={"default_price": "5500.00", "name": "O-Level Math (2027)"},
    )
    assert edit_resp.status_code == 200
    assert edit_resp.json()["default_price"] == "5500.00"
    assert edit_resp.json()["name"] == "O-Level Math (2027)"

    db_check = get_session_factory()()
    try:
        set_tenant_context(db_check, tenant_a)
        agreed = db_check.execute(
            text("SELECT agreed_price FROM subscriptions WHERE id = :sid"),
            {"sid": sub_id},
        ).scalar_one()
        assert agreed == Decimal("4000.00")
    finally:
        db_check.close()

    # 6. Cross-tenant RLS isolation: Tenant B cannot list or edit Tenant A's plans
    assert client.get("/api/v1/plans?include_archived=true", headers=headers_b).json() == []
    assert (
        client.patch(
            f"/api/v1/plans/{p1['id']}",
            headers=headers_b,
            json={"name": "Hijacked"},
        ).status_code
        == 404
    )
