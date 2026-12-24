import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from app.core.database import get_session_factory, set_tenant_context
from app.core.security import create_access_token
from app.main import app


def _require_live_postgres() -> None:
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 with a migrated PostgreSQL database to run customer API tests.")


def test_customers_endpoints_require_auth_and_forbid_delete() -> None:
    client = TestClient(app)
    customer_id = uuid.uuid4()

    assert client.get("/api/v1/customers").status_code == 401
    assert client.get(f"/api/v1/customers/{customer_id}").status_code == 401
    assert (
        client.post(
            "/api/v1/customers",
            json={"full_name": "Ali Khan", "phone": "03001234567"},
        ).status_code
        == 401
    )
    assert client.patch(f"/api/v1/customers/{customer_id}", json={"full_name": "Ali"}).status_code == 401
    assert client.delete(f"/api/v1/customers/{customer_id}").status_code == 405


def test_customer_validation_without_db() -> None:
    client = TestClient(app)
    token = create_access_token(user_id=uuid.uuid4(), tenant_id=uuid.uuid4())
    headers = {"Authorization": f"Bearer {token}"}

    # Blank name, bad phone, bad guardian_phone -> 422
    assert (
        client.post(
            "/api/v1/customers",
            headers=headers,
            json={"full_name": "   ", "phone": "03001234567"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/customers",
            headers=headers,
            json={"full_name": "Ali Khan", "phone": "12"},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/customers",
            headers=headers,
            json={"full_name": "Ali Khan", "phone": "03001234567", "guardian_phone": "abc"},
        ).status_code
        == 422
    )

    # Explicit null on required PATCH fields, invalid status, or cancellation_reason without inactive -> 422
    cid = uuid.uuid4()
    for field in ("full_name", "phone", "status"):
        assert (
            client.patch(
                f"/api/v1/customers/{cid}",
                headers=headers,
                json={field: None},
            ).status_code
            == 422
        )
    assert (
        client.patch(
            f"/api/v1/customers/{cid}",
            headers=headers,
            json={"status": "archived"},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/customers/{cid}",
            headers=headers,
            json={"full_name": "Ali", "cancellation_reason": "Moved"},
        ).status_code
        == 422
    )
    assert (
        client.get("/api/v1/customers?status=archived", headers=headers).status_code
        == 422
    )


@pytest.mark.integration
def test_customers_siblings_search_deactivation_reactivation_and_rls() -> None:
    _require_live_postgres()
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    password = "StrongPassword123!"

    reg_a = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Cust Academy A {suffix}",
            "email": f"cust-a-{suffix}@example.com",
            "password": password,
        },
    )
    assert reg_a.status_code == 201, reg_a.text
    headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
    tenant_a = uuid.UUID(reg_a.json()["workspace"]["id"])

    reg_b = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Cust Academy B {suffix}",
            "email": f"cust-b-{suffix}@example.com",
            "password": password,
        },
    )
    assert reg_b.status_code == 201
    headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}

    # 1. Create two siblings sharing parent phone + third student with distinct guardian
    c1_resp = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={
            "full_name": "  Ali Raza  ",
            "phone": "0300-1112233",
            "guardian_name": "Tariq Raza",
            "guardian_phone": "+92 300 1112233",
            "notes": "Morning batch",
        },
    )
    assert c1_resp.status_code == 201, c1_resp.text
    c1 = c1_resp.json()
    assert c1["full_name"] == "Ali Raza"
    assert c1["phone"] == "923001112233"
    assert c1["guardian_phone"] == "923001112233"
    assert c1["status"] == "active"

    c2_resp = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={
            "full_name": "Sara Raza",
            "phone": "03001112233",
            "guardian_name": "Tariq Raza",
            "guardian_phone": "03001112233",
        },
    )
    assert c2_resp.status_code == 201, c2_resp.text
    c2 = c2_resp.json()

    c3_resp = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={
            "full_name": "Bilal Ahmed",
            "phone": "0321-9876543",
            "guardian_name": "Farhan Siddiqui",
            "guardian_phone": "0345-5556667",
        },
    )
    assert c3_resp.status_code == 201
    c3 = c3_resp.json()

    # 2. Search by student name, guardian name, guardian phone, 0092 prefix, <3 digits, and SQL wildcard
    assert [r["id"] for r in client.get("/api/v1/customers?q=sara", headers=headers_a).json()] == [c2["id"]]
    assert [r["id"] for r in client.get("/api/v1/customers?q=siddiqui", headers=headers_a).json()] == [c3["id"]]
    assert [r["id"] for r in client.get("/api/v1/customers?q=555666", headers=headers_a).json()] == [c3["id"]]
    assert {r["id"] for r in client.get("/api/v1/customers?q=0092300111", headers=headers_a).json()} == {
        c1["id"],
        c2["id"],
    }
    assert client.get("/api/v1/customers?q=92", headers=headers_a).json() == []
    assert client.get("/api/v1/customers?q=%25", headers=headers_a).json() == []

    # 3. Same-tenant 404 for unknown customer UUID, detail view without subscription
    missing_id = uuid.uuid4()
    assert client.get(f"/api/v1/customers/{missing_id}", headers=headers_a).status_code == 404
    assert (
        client.patch(
            f"/api/v1/customers/{missing_id}",
            headers=headers_a,
            json={"full_name": "Nobody"},
        ).status_code
        == 404
    )

    detail_c1 = client.get(f"/api/v1/customers/{c1['id']}", headers=headers_a)
    assert detail_c1.status_code == 200
    assert detail_c1.json()["active_subscription"] is None

    # 4. Deactivate a student with NO active subscription (c3), then reactivate
    assert (
        client.patch(
            f"/api/v1/customers/{c3['id']}",
            headers=headers_a,
            json={"status": "inactive"},
        ).json()["status"]
        == "inactive"
    )
    assert (
        client.patch(
            f"/api/v1/customers/{c3['id']}",
            headers=headers_a,
            json={"status": "active", "guardian_phone": ""},
        ).json()["guardian_phone"]
        is None
    )

    # 5. Create plan & active subscription for c1, verify detail returns it, then deactivate c1
    plan_resp = client.post(
        "/api/v1/plans",
        headers=headers_a,
        json={"name": "O-Level CS", "default_price": "4500.00"},
    )
    assert plan_resp.status_code == 201
    plan_id = uuid.UUID(plan_resp.json()["id"])

    db = get_session_factory()()
    try:
        set_tenant_context(db, tenant_a)
        sub_id = db.execute(
            text(
                "INSERT INTO subscriptions (tenant_id, customer_id, plan_id, agreed_price, discount_note) "
                "VALUES (:tid, :cid, :pid, 4000.00, 'Sibling') RETURNING id"
            ),
            {"tid": tenant_a, "cid": uuid.UUID(c1["id"]), "pid": plan_id},
        ).scalar_one()
        db.commit()
    finally:
        db.close()

    detail_with_sub = client.get(f"/api/v1/customers/{c1['id']}", headers=headers_a).json()
    assert detail_with_sub["active_subscription"]["id"] == str(sub_id)
    assert detail_with_sub["active_subscription"]["plan_name"] == "O-Level CS"
    assert detail_with_sub["active_subscription"]["agreed_price"] == "4000.00"

    deact_resp = client.patch(
        f"/api/v1/customers/{c1['id']}",
        headers=headers_a,
        json={"status": "inactive", "cancellation_reason": "Moved city"},
    )
    assert deact_resp.status_code == 200
    assert deact_resp.json()["status"] == "inactive"

    db_check = get_session_factory()()
    try:
        set_tenant_context(db_check, tenant_a)
        sub_row = db_check.execute(
            text(
                "SELECT status, cancellation_reason, cancelled_at FROM subscriptions WHERE id = :sid"
            ),
            {"sid": sub_id},
        ).mappings().one()
        assert sub_row["status"] == "cancelled"
        assert sub_row["cancellation_reason"] == "Moved city"
        assert sub_row["cancelled_at"] is not None
    finally:
        db_check.close()

    # Active tab excludes c1; Former tab contains c1
    active_ids = {r["id"] for r in client.get("/api/v1/customers?status=active", headers=headers_a).json()}
    former_ids = {r["id"] for r in client.get("/api/v1/customers?status=inactive", headers=headers_a).json()}
    assert active_ids == {c2["id"], c3["id"]}
    assert former_ids == {c1["id"]}

    # Reactivate c1 -> active again, old subscription remains cancelled
    react_resp = client.patch(
        f"/api/v1/customers/{c1['id']}",
        headers=headers_a,
        json={"status": "active", "notes": ""},
    )
    assert react_resp.status_code == 200
    assert react_resp.json()["status"] == "active"
    assert react_resp.json()["notes"] is None
    assert (
        client.get(f"/api/v1/customers/{c1['id']}", headers=headers_a).json()["active_subscription"]
        is None
    )

    # 6. Cross-tenant RLS isolation: Tenant B sees 0 customers and gets 404 on detail/patch
    assert client.get("/api/v1/customers?status=all", headers=headers_b).json() == []
    assert client.get(f"/api/v1/customers/{c1['id']}", headers=headers_b).status_code == 404
    assert (
        client.patch(
            f"/api/v1/customers/{c1['id']}",
            headers=headers_b,
            json={"full_name": "Hijacked"},
        ).status_code
        == 404
    )
