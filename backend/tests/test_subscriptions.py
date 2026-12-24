from datetime import UTC, date, datetime
from decimal import Decimal
import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from app.core.database import get_session_factory, set_tenant_context
from app.core.security import create_access_token
from app.main import app
from app.modules.payments.balance import (
    compute_fee_status,
    get_current_billing_period,
    is_cancelled_in_current_period,
)


def _require_live_postgres() -> None:
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 with a migrated PostgreSQL database to run subscription tests.")


def test_subscriptions_endpoints_require_auth_and_forbid_delete() -> None:
    client = TestClient(app)
    sub_id = uuid.uuid4()

    assert client.get("/api/v1/subscriptions").status_code == 401
    assert (
        client.post(
            "/api/v1/subscriptions",
            json={"customer_id": str(uuid.uuid4()), "plan_id": str(uuid.uuid4())},
        ).status_code
        == 401
    )
    assert client.patch(f"/api/v1/subscriptions/{sub_id}", json={"agreed_price": "100.00"}).status_code == 401
    assert client.get(f"/api/v1/subscriptions/{sub_id}/exit-summary").status_code == 401
    assert client.post(f"/api/v1/subscriptions/{sub_id}/cancel", json={}).status_code == 401
    assert client.delete(f"/api/v1/subscriptions/{sub_id}").status_code == 405


def test_subscription_validation_without_db() -> None:
    client = TestClient(app)
    token = create_access_token(user_id=uuid.uuid4(), tenant_id=uuid.uuid4())
    headers = {"Authorization": f"Bearer {token}"}

    # Negative price, 11-integer-digit overflow, >2 decimals -> 422
    for bad_price in ("-1.00", "99999999999", "5000.123"):
        assert (
            client.post(
                "/api/v1/subscriptions",
                headers=headers,
                json={
                    "customer_id": str(uuid.uuid4()),
                    "plan_id": str(uuid.uuid4()),
                    "agreed_price": bad_price,
                },
            ).status_code
            == 422
        )

    sub_id = uuid.uuid4()
    assert (
        client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            headers=headers,
            json={"agreed_price": None},
        ).status_code
        == 422
    )
    assert (
        client.patch(
            f"/api/v1/subscriptions/{sub_id}",
            headers=headers,
            json={"agreed_price": "99999999999"},
        ).status_code
        == 422
    )

    # Neither or both plan_id and custom_plan -> 422
    assert (
        client.post(
            "/api/v1/subscriptions",
            headers=headers,
            json={"customer_id": str(uuid.uuid4())},
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/subscriptions",
            headers=headers,
            json={
                "customer_id": str(uuid.uuid4()),
                "plan_id": str(uuid.uuid4()),
                "custom_plan": {"name": "Custom", "default_price": "1000.00"},
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/subscriptions",
            headers=headers,
            json={
                "customer_id": str(uuid.uuid4()),
                "custom_plan": {"name": "   ", "default_price": "-10.00"},
            },
        ).status_code
        == 422
    )


def test_compute_fee_status_unit_cases() -> None:
    # Free scholarship plan -> always paid
    assert compute_fee_status(
        Decimal("0.00"), Decimal("0.00"), date(2026, 12, 1), date(2026, 12, 10), 5
    ) == (Decimal("0.00"), "paid")

    # Partial payment -> partial regardless of grace day
    assert compute_fee_status(
        Decimal("5000.00"), Decimal("2000.00"), date(2026, 12, 1), date(2026, 12, 10), 5
    ) == (Decimal("3000.00"), "partial")

    # Day 5 within grace_period_days=5 -> due; day 6 -> overdue
    assert compute_fee_status(
        Decimal("5000.00"), Decimal("0.00"), date(2026, 12, 1), date(2026, 12, 5), 5
    ) == (Decimal("5000.00"), "due")
    assert compute_fee_status(
        Decimal("5000.00"), Decimal("0.00"), date(2026, 12, 1), date(2026, 12, 6), 5
    ) == (Decimal("5000.00"), "overdue")

    # Prior billing_period -> overdue even on day 1
    assert compute_fee_status(
        Decimal("5000.00"), Decimal("0.00"), date(2026, 11, 1), date(2026, 12, 1), 5
    ) == (Decimal("5000.00"), "overdue")

    # UTC-to-tenant-timezone month boundary check (2026-12-31 20:00 UTC is 2027-01-01 01:00 in Asia/Karachi)
    utc_boundary = datetime(2026, 12, 31, 20, 0, tzinfo=UTC)
    assert is_cancelled_in_current_period(utc_boundary, "Asia/Karachi", date(2027, 1, 1)) is True
    assert is_cancelled_in_current_period(utc_boundary, "Asia/Karachi", date(2026, 12, 1)) is False


@pytest.mark.integration
def test_subscriptions_lifecycle_pricing_exit_summary_and_rls() -> None:
    _require_live_postgres()
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    password = "StrongPassword123!"

    reg_a = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Sub Academy A {suffix}",
            "email": f"sub-a-{suffix}@example.com",
            "password": password,
        },
    )
    assert reg_a.status_code == 201, reg_a.text
    headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
    tenant_a = uuid.UUID(reg_a.json()["workspace"]["id"])
    tz_a = reg_a.json()["workspace"]["timezone"]

    reg_b = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Sub Academy B {suffix}",
            "email": f"sub-b-{suffix}@example.com",
            "password": password,
        },
    )
    assert reg_b.status_code == 201
    headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}

    # Create plans (1 active, 1 archived) and students (1 active, 1 inactive)
    plan1 = client.post(
        "/api/v1/plans",
        headers=headers_a,
        json={"name": "O-Level Bundle", "default_price": "5000.00"},
    ).json()
    plan_arch = client.post(
        "/api/v1/plans",
        headers=headers_a,
        json={"name": "Old Course", "default_price": "3000.00"},
    ).json()
    client.patch(
        f"/api/v1/plans/{plan_arch['id']}",
        headers=headers_a,
        json={"is_active": False},
    )

    c_active = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Hamza Tariq", "phone": "03001112244"},
    ).json()
    c_inactive = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Former Student", "phone": "03001112255"},
    ).json()
    client.patch(
        f"/api/v1/customers/{c_inactive['id']}",
        headers=headers_a,
        json={"status": "inactive"},
    )

    # 1. Reject archived plan and inactive customer -> 400
    assert (
        client.post(
            "/api/v1/subscriptions",
            headers=headers_a,
            json={"customer_id": c_active["id"], "plan_id": plan_arch["id"]},
        ).status_code
        == 400
    )
    assert (
        client.post(
            "/api/v1/subscriptions",
            headers=headers_a,
            json={"customer_id": c_inactive["id"], "plan_id": plan1["id"]},
        ).status_code
        == 400
    )

    # 2. Assign plan with custom agreed_price & discount_note -> 201
    s1_resp = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={
            "customer_id": c_active["id"],
            "plan_id": plan1["id"],
            "agreed_price": "4000.00",
            "discount_note": "Sibling discount",
        },
    )
    assert s1_resp.status_code == 201, s1_resp.text
    s1 = s1_resp.json()
    assert s1["agreed_price"] == "4000.00"
    assert s1["discount_note"] == "Sibling discount"
    assert s1["plan_name"] == "O-Level Bundle"
    assert s1["billing_anchor_day"] == 1
    assert s1["status"] == "active"

    # 3. Second active subscription for same customer -> 409 Conflict
    assert (
        client.post(
            "/api/v1/subscriptions",
            headers=headers_a,
            json={"customer_id": c_active["id"], "plan_id": plan1["id"]},
        ).status_code
        == 409
    )

    # 4. Edit base plan default_price -> subscription agreed_price stays 4000.00
    client.patch(
        f"/api/v1/plans/{plan1['id']}",
        headers=headers_a,
        json={"default_price": "6000.00"},
    )
    listed = client.get(
        f"/api/v1/subscriptions?customer_id={c_active['id']}",
        headers=headers_a,
    ).json()
    assert len(listed) == 1
    assert listed[0]["agreed_price"] == "4000.00"

    # 5. Insert partial payment (2000.00) -> check exit-summary and reject price < paid_this_month
    current_period = get_current_billing_period(tz_a)
    db = get_session_factory()()
    try:
        set_tenant_context(db, tenant_a)
        db.execute(
            text(
                "INSERT INTO payments (tenant_id, subscription_id, customer_id, amount, billing_period) "
                "VALUES (:tid, :sid, :cid, 2000.00, :period)"
            ),
            {
                "tid": tenant_a,
                "sid": uuid.UUID(s1["id"]),
                "cid": uuid.UUID(c_active["id"]),
                "period": current_period,
            },
        )
        db.commit()
    finally:
        db.close()

    summary = client.get(
        f"/api/v1/subscriptions/{s1['id']}/exit-summary",
        headers=headers_a,
    )
    assert summary.status_code == 200
    assert summary.json() == {
        "subscription_id": s1["id"],
        "billing_period": current_period.isoformat(),
        "agreed_price": "4000.00",
        "paid_this_month": "2000.00",
        "pending_balance": "2000.00",
        "fee_status": "partial",
    }

    assert (
        client.patch(
            f"/api/v1/subscriptions/{s1['id']}",
            headers=headers_a,
            json={"agreed_price": "1500.00"},
        ).status_code
        == 400
    )
    ok_patch = client.patch(
        f"/api/v1/subscriptions/{s1['id']}",
        headers=headers_a,
        json={"agreed_price": "2500.00", "discount_note": ""},
    )
    assert ok_patch.status_code == 200
    assert ok_patch.json()["agreed_price"] == "2500.00"
    assert ok_patch.json()["discount_note"] is None

    # 6. Cancel subscription -> 200; re-cancel or patch after cancel -> 409
    cancel_resp = client.post(
        f"/api/v1/subscriptions/{s1['id']}/cancel",
        headers=headers_a,
        json={"cancellation_reason": "Switching package"},
    )
    assert cancel_resp.status_code == 200
    assert cancel_resp.json()["status"] == "cancelled"
    assert cancel_resp.json()["cancellation_reason"] == "Switching package"
    assert cancel_resp.json()["cancelled_at"] is not None

    assert (
        client.post(f"/api/v1/subscriptions/{s1['id']}/cancel", headers=headers_a).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/subscriptions/{s1['id']}",
            headers=headers_a,
            json={"agreed_price": "3000.00"},
        ).status_code
        == 409
    )

    # 7. Customer detail reflects active_subscription cleared after cancel, then populated on re-enroll
    assert (
        client.get(f"/api/v1/customers/{c_active['id']}", headers=headers_a).json()[
            "active_subscription"
        ]
        is None
    )
    s2_resp = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_active["id"], "plan_id": plan1["id"]},
    )
    assert s2_resp.status_code == 201
    assert s2_resp.json()["agreed_price"] == "6000.00"
    assert (
        client.get(f"/api/v1/customers/{c_active['id']}", headers=headers_a).json()[
            "active_subscription"
        ]["id"]
        == s2_resp.json()["id"]
    )

    # 8. Cross-tenant RLS isolation (including cancel 404 & Tenant B plan + Tenant A customer 404)
    plan_b = client.post(
        "/api/v1/plans",
        headers=headers_b,
        json={"name": "Tenant B Plan", "default_price": "3000.00"},
    ).json()
    assert client.get("/api/v1/subscriptions", headers=headers_b).json() == []
    assert (
        client.get(f"/api/v1/subscriptions/{s1['id']}/exit-summary", headers=headers_b).status_code
        == 404
    )
    assert (
        client.patch(
            f"/api/v1/subscriptions/{s2_resp.json()['id']}",
            headers=headers_b,
            json={"agreed_price": "100.00"},
        ).status_code
        == 404
    )
    assert (
        client.post(
            f"/api/v1/subscriptions/{s2_resp.json()['id']}/cancel",
            headers=headers_b,
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/subscriptions",
            headers=headers_b,
            json={"customer_id": c_active["id"], "plan_id": plan1["id"]},
        ).status_code
        == 404
    )
    assert (
        client.post(
            "/api/v1/subscriptions",
            headers=headers_b,
            json={"customer_id": c_active["id"], "plan_id": plan_b["id"]},
        ).status_code
        == 404
    )



@pytest.mark.integration
def test_build_custom_plan_atomically_and_customer_list_summary() -> None:
    _require_live_postgres()
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]

    reg = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Build Plan Academy {suffix}",
            "email": f"build-plan-{suffix}@example.com",
            "password": "StrongPassword123!",
        },
    )
    assert reg.status_code == 201, reg.text
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}

    child_one = client.post(
        "/api/v1/customers",
        headers=headers,
        json={"full_name": "Child One", "phone": "03001110001", "guardian_phone": "03009990000"},
    ).json()
    child_two = client.post(
        "/api/v1/customers",
        headers=headers,
        json={"full_name": "Child Two", "phone": "03001110002", "guardian_phone": "03009990000"},
    ).json()

    # Before assigning plans, list_customers reports active_subscription=None
    initial_list = {
        row["id"]: row for row in client.get("/api/v1/customers", headers=headers).json()
    }
    assert initial_list[child_one["id"]]["active_subscription"] is None
    assert initial_list[child_two["id"]]["active_subscription"] is None

    # Create a custom plan on the spot and assign with a sibling override price
    custom_sub_resp = client.post(
        "/api/v1/subscriptions",
        headers=headers,
        json={
            "customer_id": child_one["id"],
            "custom_plan": {
                "name": "Custom Sibling Track",
                "default_price": "5000.00",
                "billing_cycle_days": 30,
            },
            "agreed_price": "4000.00",
            "discount_note": "Sibling custom rate",
        },
    )
    assert custom_sub_resp.status_code == 201, custom_sub_resp.text
    custom_sub = custom_sub_resp.json()
    assert custom_sub["plan_name"] == "Custom Sibling Track"
    assert custom_sub["agreed_price"] == "4000.00"

    # Stored plan is persisted and reusable in /plans
    stored_plans = client.get("/api/v1/plans", headers=headers).json()
    assert len(stored_plans) == 1
    assert stored_plans[0]["id"] == custom_sub["plan_id"]
    assert stored_plans[0]["name"] == "Custom Sibling Track"
    assert stored_plans[0]["default_price"] == "5000.00"

    # Customer list shows Child One's active_subscription and Child Two still unassigned
    mid_list = {
        row["id"]: row for row in client.get("/api/v1/customers", headers=headers).json()
    }
    assert mid_list[child_one["id"]]["active_subscription"]["plan_name"] == "Custom Sibling Track"
    assert mid_list[child_one["id"]]["active_subscription"]["agreed_price"] == "4000.00"
    assert mid_list[child_two["id"]]["active_subscription"] is None

    # Atomicity: if child_one already has a subscription, custom_plan must roll back with 0 orphan plans
    conflict_custom = client.post(
        "/api/v1/subscriptions",
        headers=headers,
        json={
            "customer_id": child_one["id"],
            "custom_plan": {"name": "Orphan Check Plan", "default_price": "3000.00"},
        },
    )
    assert conflict_custom.status_code == 409
    assert [p["name"] for p in client.get("/api/v1/plans", headers=headers).json()] == [
        "Custom Sibling Track"
    ]

    # Duplicate active plan name on custom_plan -> 409
    dup_plan = client.post(
        "/api/v1/subscriptions",
        headers=headers,
        json={
            "customer_id": child_two["id"],
            "custom_plan": {"name": "Custom Sibling Track", "default_price": "5000.00"},
        },
    )
    assert dup_plan.status_code == 409

    # Assign stored plan to Child Two succeeds cleanly
    stored_assign = client.post(
        "/api/v1/subscriptions",
        headers=headers,
        json={"customer_id": child_two["id"], "plan_id": stored_plans[0]["id"]},
    )
    assert stored_assign.status_code == 201
    final_list = {
        row["id"]: row for row in client.get("/api/v1/customers", headers=headers).json()
    }
    assert final_list[child_two["id"]]["active_subscription"]["plan_name"] == "Custom Sibling Track"
    assert final_list[child_two["id"]]["active_subscription"]["agreed_price"] == "5000.00"
