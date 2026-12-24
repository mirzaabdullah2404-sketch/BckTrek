from datetime import date
import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text

from app.core.database import get_session_factory, set_tenant_context
from app.core.security import create_access_token
from app.main import app
from app.modules.payments.balance import (
    get_billing_period_utc_bounds,
    get_tenant_local_today,
)


def _require_live_postgres() -> None:
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 with a migrated PostgreSQL database to run dashboard tests.")


def test_dashboard_endpoints_require_auth_and_validate_tab() -> None:
    client = TestClient(app)
    assert client.get("/api/v1/dashboard/summary").status_code == 401
    assert client.get("/api/v1/dashboard/students").status_code == 401

    token = create_access_token(user_id=uuid.uuid4(), tenant_id=uuid.uuid4())
    headers = {"Authorization": f"Bearer {token}"}
    assert client.get("/api/v1/dashboard/students?tab=invalid", headers=headers).status_code == 422


def test_billing_period_utc_bounds_timezone() -> None:
    start_utc, end_utc = get_billing_period_utc_bounds("Asia/Karachi", date(2026, 12, 15))
    # Asia/Karachi is UTC+5 year-round -> Dec 1 00:00 PKT == Nov 30 19:00 UTC
    assert start_utc.isoformat() == "2026-11-30T19:00:00+00:00"
    assert end_utc.isoformat() == "2026-12-31T19:00:00+00:00"


@pytest.mark.integration
def test_dashboard_summary_tabs_exit_balances_and_rls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_live_postgres()
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    password = "StrongPassword123!"

    reg_a = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Dash Academy A {suffix}",
            "email": f"dash-a-{suffix}@example.com",
            "password": password,
            "currency": "PKR",
            "timezone": "Asia/Karachi",
        },
    )
    assert reg_a.status_code == 201, reg_a.text
    headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
    tenant_a = uuid.UUID(reg_a.json()["workspace"]["id"])
    tz_a = reg_a.json()["workspace"]["timezone"]

    reg_b = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Dash Academy B {suffix}",
            "email": f"dash-b-{suffix}@example.com",
            "password": password,
        },
    )
    assert reg_b.status_code == 201
    headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}
    tenant_b = uuid.UUID(reg_b.json()["workspace"]["id"])

    plan_5k = client.post(
        "/api/v1/plans",
        headers=headers_a,
        json={"name": "Monthly Standard", "default_price": "5000.00"},
    ).json()

    # 1. Paid student (5000 / 5000)
    c_paid = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Amina Paid", "phone": "03001110001"},
    ).json()
    s_paid = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_paid["id"], "plan_id": plan_5k["id"]},
    ).json()
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers_a,
            json={"subscription_id": s_paid["id"], "amount": "5000.00"},
        ).status_code
        == 201
    )

    # 2. Zero-price active student -> also classified as paid
    c_zero = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Azhar Free", "phone": "03001110008"},
    ).json()
    client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_zero["id"], "plan_id": plan_5k["id"], "agreed_price": "0.00"},
    )

    # 3. Partial student (2000 / 5000)
    c_partial = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Bilal Partial", "phone": "03001110002"},
    ).json()
    s_partial = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_partial["id"], "plan_id": plan_5k["id"]},
    ).json()
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers_a,
            json={"subscription_id": s_partial["id"], "amount": "2000.00"},
        ).status_code
        == 201
    )

    # 4. Active re-enrolled student with paid Plan B AND unpaid Plan A (3000 - 1000 = 2000 exit balance)
    c_reenroll = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Cyrus Reenroll", "phone": "03001110009"},
    ).json()
    s_reenroll_a = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_reenroll["id"], "plan_id": plan_5k["id"], "agreed_price": "3000.00"},
    ).json()
    client.post(
        "/api/v1/payments",
        headers=headers_a,
        json={"subscription_id": s_reenroll_a["id"], "amount": "1000.00"},
    )
    client.post(f"/api/v1/subscriptions/{s_reenroll_a['id']}/cancel", headers=headers_a)
    s_reenroll_b = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_reenroll["id"], "plan_id": plan_5k["id"], "agreed_price": "2000.00"},
    ).json()
    client.post(
        "/api/v1/payments",
        headers=headers_a,
        json={"subscription_id": s_reenroll_b["id"], "amount": "2000.00"},
    )

    # 5. Unpaid (due / overdue) student (0 / 4000 custom pricing)
    c_unpaid = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Danyal Unpaid", "phone": "03001110003"},
    ).json()
    client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_unpaid["id"], "plan_id": plan_5k["id"], "agreed_price": "4000.00"},
    )

    # 6. Active student without any plan (no_plan, clean)
    c_no_plan = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Esha NoPlan", "phone": "03001110004"},
    ).json()

    # 7. Active no_plan student with current-month cancelled subscription & unpaid exit balance (3000 - 1000 = 2000)
    c_active_exit = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Farhan ExitOpen", "phone": "03001110005"},
    ).json()
    s_active_exit = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={
            "customer_id": c_active_exit["id"],
            "plan_id": plan_5k["id"],
            "agreed_price": "3000.00",
        },
    ).json()
    client.post(
        "/api/v1/payments",
        headers=headers_a,
        json={"subscription_id": s_active_exit["id"], "amount": "1000.00"},
    )
    client.post(
        f"/api/v1/subscriptions/{s_active_exit['id']}/cancel",
        headers=headers_a,
        json={"cancellation_reason": "Paused mid-month"},
    )

    # 8. Former inactive student who paid off Plan 1 (1000) AND left unpaid Plan 2 (4000 - 1500 = 2500)
    c_former_exit = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Gohar FormerExit", "phone": "03001110006"},
    ).json()
    s_former_1 = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={
            "customer_id": c_former_exit["id"],
            "plan_id": plan_5k["id"],
            "agreed_price": "1000.00",
        },
    ).json()
    client.post(
        "/api/v1/payments",
        headers=headers_a,
        json={"subscription_id": s_former_1["id"], "amount": "1000.00"},
    )
    client.post(f"/api/v1/subscriptions/{s_former_1['id']}/cancel", headers=headers_a)
    s_former_exit = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={
            "customer_id": c_former_exit["id"],
            "plan_id": plan_5k["id"],
            "agreed_price": "4000.00",
        },
    ).json()
    client.post(
        "/api/v1/payments",
        headers=headers_a,
        json={"subscription_id": s_former_exit["id"], "amount": "1500.00"},
    )
    assert (
        client.patch(
            f"/api/v1/customers/{c_former_exit['id']}",
            headers=headers_a,
            json={"status": "inactive", "cancellation_reason": "Moved city"},
        ).status_code
        == 200
    )

    # 9. Former inactive student cancelled in a PRIOR billing period (should have null balance)
    c_former_old = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Huma PriorFormer", "phone": "03001110007"},
    ).json()
    s_former_old = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_former_old["id"], "plan_id": plan_5k["id"]},
    ).json()
    client.patch(
        f"/api/v1/customers/{c_former_old['id']}",
        headers=headers_a,
        json={"status": "inactive"},
    )
    db = get_session_factory()()
    try:
        set_tenant_context(db, tenant_a)
        db.execute(
            text("UPDATE subscriptions SET cancelled_at = :old_dt WHERE id = :sid"),
            {"old_dt": date(2025, 1, 15), "sid": uuid.UUID(s_former_old["id"])},
        )
        db.commit()
    finally:
        db.close()

    # Deterministic grace boundary check (works on EVERY day of month including 1st and 29..31):
    # Test grace day 5 (due) vs day 6 (overdue), plus grace=0 on day 1 -> overdue.
    real_today = get_tenant_local_today(tz_a)
    day_1 = real_today.replace(day=1)
    day_5 = real_today.replace(day=5)
    day_6 = real_today.replace(day=6)

    client.patch("/api/v1/workspace", headers=headers_a, json={"grace_period_days": 5})
    monkeypatch.setattr("app.modules.dashboard.service.get_tenant_local_today", lambda _tz: day_5)
    summary_due = client.get("/api/v1/dashboard/summary", headers=headers_a)
    assert summary_due.status_code == 200, summary_due.text
    sd = summary_due.json()
    assert sd["active_students_count"] == 7
    # Collected = 5000 (paid) + 2000 (partial) + 1000+2000 (reenroll) + 1000 (active exit) + 1000+1500 (former) = 13500.00
    assert sd["collected_this_month"] == "13500.00"
    # Pending = 3000 (partial) + 2000 (reenroll exit) + 4000 (unpaid) + 2000 (active exit) + 2500 (former exit) = 13500.00
    assert sd["total_pending"] == "13500.00"
    assert sd["overdue_count"] == 0
    unpaid_due = client.get("/api/v1/dashboard/students?tab=unpaid", headers=headers_a).json()
    assert len(unpaid_due) == 1 and unpaid_due[0]["fee_status"] == "due"

    monkeypatch.setattr("app.modules.dashboard.service.get_tenant_local_today", lambda _tz: day_6)
    summary_overdue = client.get("/api/v1/dashboard/summary", headers=headers_a).json()
    assert summary_overdue["overdue_count"] == 1
    unpaid_overdue = client.get("/api/v1/dashboard/students?tab=unpaid", headers=headers_a).json()
    assert unpaid_overdue[0]["fee_status"] == "overdue"

    # Also verify grace_period_days=0 triggers overdue on day 1
    client.patch("/api/v1/workspace", headers=headers_a, json={"grace_period_days": 0})
    monkeypatch.setattr("app.modules.dashboard.service.get_tenant_local_today", lambda _tz: day_1)
    assert client.get("/api/v1/dashboard/summary", headers=headers_a).json()["overdue_count"] == 1

    # Verify all 5 tabs + Math Guarantee
    all_rows = client.get("/api/v1/dashboard/students?tab=all", headers=headers_a).json()
    paid_rows = client.get("/api/v1/dashboard/students?tab=paid", headers=headers_a).json()
    partial_rows = client.get("/api/v1/dashboard/students?tab=partial", headers=headers_a).json()
    unpaid_rows = client.get("/api/v1/dashboard/students?tab=unpaid", headers=headers_a).json()
    former_rows = client.get("/api/v1/dashboard/students?tab=former", headers=headers_a).json()

    assert len(all_rows) == 7
    active_with_plan = [r for r in all_rows if r["subscription_id"] is not None]
    assert len(paid_rows) + len(partial_rows) + len(unpaid_rows) == len(active_with_plan)
    assert {r["customer_id"] for r in paid_rows} == {c_paid["id"], c_zero["id"], c_reenroll["id"]}
    assert [r["customer_id"] for r in partial_rows] == [c_partial["id"]]
    assert [r["customer_id"] for r in unpaid_rows] == [c_unpaid["id"]]

    by_id_all = {r["customer_id"]: r for r in all_rows}
    # Re-enrolled student has active paid plan B AND independent exit_balances for unpaid plan A
    reenroll_row = by_id_all[c_reenroll["id"]]
    assert reenroll_row["subscription_id"] == s_reenroll_b["id"]
    assert reenroll_row["settleable_subscription_id"] is None
    assert reenroll_row["pending_balance"] == "0.00"
    assert len(reenroll_row["exit_balances"]) == 1
    assert reenroll_row["exit_balances"][0]["subscription_id"] == s_reenroll_a["id"]
    assert reenroll_row["exit_balances"][0]["pending_balance"] == "2000.00"

    assert by_id_all[c_no_plan["id"]]["fee_status"] == "no_plan"
    assert by_id_all[c_no_plan["id"]]["agreed_price"] is None
    assert by_id_all[c_no_plan["id"]]["pending_balance"] is None

    exit_open_row = by_id_all[c_active_exit["id"]]
    assert exit_open_row["fee_status"] == "no_plan"
    assert exit_open_row["settleable_subscription_id"] == s_active_exit["id"]
    assert exit_open_row["pending_balance"] == "2000.00"

    assert len(former_rows) == 2
    by_id_former = {r["customer_id"]: r for r in former_rows}
    # Former student: customer-wide paid_this_month == 2500.00 (1000 + 1500), while exit_balances[0] has 4000/1500/2500
    assert by_id_former[c_former_exit["id"]]["fee_status"] == "former"
    assert by_id_former[c_former_exit["id"]]["settleable_subscription_id"] == s_former_exit["id"]
    assert by_id_former[c_former_exit["id"]]["agreed_price"] == "4000.00"
    assert by_id_former[c_former_exit["id"]]["paid_this_month"] == "2500.00"
    assert by_id_former[c_former_exit["id"]]["pending_balance"] == "2500.00"
    assert by_id_former[c_former_exit["id"]]["exit_balances"][0]["paid_this_month"] == "1500.00"

    assert by_id_former[c_former_old["id"]]["fee_status"] == "former"
    assert by_id_former[c_former_old["id"]]["settleable_subscription_id"] is None
    assert by_id_former[c_former_old["id"]]["agreed_price"] is None
    assert by_id_former[c_former_old["id"]]["pending_balance"] is None
    assert by_id_former[c_former_old["id"]]["paid_this_month"] == "0.00"

    # Settle former student's exit balance -> summary & former row update cleanly
    settle_resp = client.post(
        "/api/v1/payments",
        headers=headers_a,
        json={"subscription_id": s_former_exit["id"], "amount": "2500.00"},
    )
    assert settle_resp.status_code == 201

    after_summary = client.get("/api/v1/dashboard/summary", headers=headers_a).json()
    assert after_summary["collected_this_month"] == "16000.00"
    assert after_summary["total_pending"] == "11000.00"

    after_former = {
        r["customer_id"]: r
        for r in client.get("/api/v1/dashboard/students?tab=former", headers=headers_a).json()
    }[c_former_exit["id"]]
    assert after_former["settleable_subscription_id"] is None
    assert after_former["agreed_price"] is None
    assert after_former["pending_balance"] is None
    assert after_former["paid_this_month"] == "5000.00"
    assert after_former["fee_status"] == "former"

    # Cross-tenant RLS isolation: Tenant B sees empty dashboard
    b_summary = client.get("/api/v1/dashboard/summary", headers=headers_b).json()
    assert b_summary["active_students_count"] == 0
    assert b_summary["collected_this_month"] == "0.00"
    assert b_summary["total_pending"] == "0.00"
    assert b_summary["overdue_count"] == 0
    assert client.get("/api/v1/dashboard/students?tab=all", headers=headers_b).json() == []

    # Deactivated tenant returns 403 on dashboard routes
    db = get_session_factory()()
    try:
        set_tenant_context(db, tenant_b)
        res = db.execute(
            text("UPDATE public.tenants SET is_active = false WHERE id = :tid"),
            {"tid": tenant_b},
        )
        assert res.rowcount == 1
        db.commit()
    finally:
        db.close()

    assert client.get("/api/v1/dashboard/summary", headers=headers_b).status_code == 403
    assert client.get("/api/v1/dashboard/students?tab=all", headers=headers_b).status_code == 403
