from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from decimal import Decimal
import os
import uuid

from fastapi.testclient import TestClient
import httpx
import pytest
from sqlalchemy import text

from app.core.config import Settings, get_settings
from app.core.database import get_session_factory, set_tenant_context
from app.core.security import create_access_token
from app.main import app
from app.modules.payments.balance import get_current_billing_period, get_tenant_local_today
from app.modules.payments.service import dispatch_sheets_sync


def _require_live_postgres() -> None:
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 with a migrated PostgreSQL database to run payment API tests.")


def test_payments_endpoints_require_auth_and_are_append_only() -> None:
    client = TestClient(app)
    sub_id = uuid.uuid4()
    pay_id = uuid.uuid4()

    assert (
        client.post(
            "/api/v1/payments",
            json={"subscription_id": str(sub_id), "amount": "1000.00"},
        ).status_code
        == 401
    )
    assert client.get(f"/api/v1/subscriptions/{sub_id}/payments").status_code == 401

    # Append-only ledger: no UPDATE or DELETE routes exist
    assert client.patch(f"/api/v1/payments/{pay_id}", json={"amount": "1.00"}).status_code in (
        404,
        405,
    )
    assert client.delete(f"/api/v1/payments/{pay_id}").status_code in (404, 405)


def test_payment_validation_without_db() -> None:
    client = TestClient(app)
    token = create_access_token(user_id=uuid.uuid4(), tenant_id=uuid.uuid4())
    headers = {"Authorization": f"Bearer {token}"}
    sub_id = str(uuid.uuid4())

    for bad_amount in ("0.00", "-100.00", "99999999999", "500.123"):
        assert (
            client.post(
                "/api/v1/payments",
                headers=headers,
                json={"subscription_id": sub_id, "amount": bad_amount},
            ).status_code
            == 422
        )

    # billing_period must be the 1st of a month
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers,
            json={
                "subscription_id": sub_id,
                "amount": "1000.00",
                "billing_period": "2026-12-15",
            },
        ).status_code
        == 422
    )

    # invalid payment_method & whitespace idempotency_key -> 422
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers,
            json={
                "subscription_id": sub_id,
                "amount": "1000.00",
                "payment_method": "crypto",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers,
            json={
                "subscription_id": sub_id,
                "amount": "1000.00",
                "idempotency_key": "   ",
            },
        ).status_code
        == 422
    )


def test_webhook_config_validation_and_dispatch(monkeypatch: pytest.MonkeyPatch, caplog) -> None:
    s_dev = Settings(
        DATABASE_URL="postgresql+psycopg://app:pass@localhost:5432/db",
        JWT_SECRET="x" * 32,
        SHEETS_SYNC_WEBHOOK_URL="   ",
    )
    assert s_dev.SHEETS_SYNC_WEBHOOK_URL is None

    with pytest.raises(ValueError):
        Settings(
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg://app:pass@localhost:5432/db",
            JWT_SECRET="x" * 32,
            SHEETS_SYNC_WEBHOOK_URL="http://n8n.example.com/hook",
        )

    s_ok = Settings(
        APP_ENV="production",
        DATABASE_URL="postgresql+psycopg://app:pass@localhost:5432/db",
        JWT_SECRET="x" * 32,
        AUTOMATION_SECRET="secret-automation-value-123",
        SHEETS_SYNC_WEBHOOK_URL="https://n8n.example.com/webhook/payments?token=abc",
    )
    monkeypatch.setattr("app.modules.payments.service.get_settings", lambda: s_ok)

    captured: list[dict] = []

    class _FakeResp:
        def raise_for_status(self) -> None:
            return None

    class _FakeClient:
        def __init__(self, *, timeout: float, follow_redirects: bool) -> None:
            self.timeout = timeout
            self.follow_redirects = follow_redirects

        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb) -> None:
            return None

        def post(self, url: str, json: dict, headers: dict):
            captured.append(
                {
                    "url": url,
                    "json": json,
                    "headers": headers,
                    "timeout": self.timeout,
                    "follow_redirects": self.follow_redirects,
                }
            )
            return _FakeResp()

    monkeypatch.setattr(httpx, "Client", _FakeClient)
    dispatch_sheets_sync(
        "https://n8n.example.com/webhook/payments?token=abc",
        {"payment_id": "p-1", "amount": "2000.00"},
    )
    assert len(captured) == 1
    assert captured[0]["follow_redirects"] is False
    assert captured[0]["headers"]["X-Automation-Secret"] == "secret-automation-value-123"
    assert captured[0]["json"]["payment_id"] == "p-1"

    class _FailClient(_FakeClient):
        def post(self, url: str, json: dict, headers: dict):
            raise httpx.ConnectError("connection refused")

    monkeypatch.setattr(httpx, "Client", _FailClient)
    with caplog.at_level("WARNING"):
        dispatch_sheets_sync(
            "https://n8n.example.com/webhook/payments?token=abc",
            {"payment_id": "p-2"},
        )
    assert "p-2" in caplog.text
    assert "token=abc" not in caplog.text

    # Formula/CSV injection cells sanitized for Sheets export
    from app.modules.payments.service import _sanitize_sheets_cell

    assert _sanitize_sheets_cell("=HYPERLINK(\"http://x\")") == "'=HYPERLINK(\"http://x\")"
    assert _sanitize_sheets_cell("+cmd|calc") == "'+cmd|calc"
    assert _sanitize_sheets_cell("-2+3") == "'-2+3"
    assert _sanitize_sheets_cell("@SUM(1,2)") == "'@SUM(1,2)"
    assert _sanitize_sheets_cell("Ali Khan") == "Ali Khan"


@pytest.mark.integration
def test_payments_partial_idempotency_exit_settlement_and_rls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_live_postgres()
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    password = "StrongPassword123!"

    reg_a = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Pay Academy A {suffix}",
            "email": f"pay-a-{suffix}@example.com",
            "password": password,
        },
    )
    assert reg_a.status_code == 201, reg_a.text
    headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
    tenant_a = uuid.UUID(reg_a.json()["workspace"]["id"])
    tz_a = reg_a.json()["workspace"]["timezone"]
    current_period = get_current_billing_period(tz_a)

    reg_b = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Pay Academy B {suffix}",
            "email": f"pay-b-{suffix}@example.com",
            "password": password,
        },
    )
    assert reg_b.status_code == 201
    headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}

    plan = client.post(
        "/api/v1/plans",
        headers=headers_a,
        json={"name": "Full Science", "default_price": "5000.00"},
    ).json()
    c1 = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Omar Farooq", "phone": "03001112266"},
    ).json()
    c2 = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Hira Khan", "phone": "03001112277"},
    ).json()
    s1 = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c1["id"], "plan_id": plan["id"]},
    ).json()
    s2 = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c2["id"], "plan_id": plan["id"]},
    ).json()

    # 1. Non-current billing_period rejected with 400
    prior_month = (current_period - timedelta(days=1)).replace(day=1)
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers_a,
            json={
                "subscription_id": s1["id"],
                "amount": "1000.00",
                "billing_period": prior_month.isoformat(),
            },
        ).status_code
        == 400
    )

    # 2. Partial cash flow: 5000 -> pay 2000 (partial, 3000 remaining) + webhook BackgroundTask check
    base_settings = get_settings()
    webhook_calls: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        "app.modules.payments.service.get_settings",
        lambda: base_settings.model_copy(
            update={"SHEETS_SYNC_WEBHOOK_URL": "http://localhost:5678/webhook/test-sheets"}
        ),
    )
    monkeypatch.setattr(
        "app.modules.payments.service.dispatch_sheets_sync",
        lambda url, payload: webhook_calls.append((url, payload)),
    )

    idem_1 = f"web-{uuid.uuid4()}"
    p1_resp = client.post(
        "/api/v1/payments",
        headers=headers_a,
        json={
            "subscription_id": s1["id"],
            "amount": "2000.00",
            "payment_method": "cash",
            "note": "First installment",
            "idempotency_key": idem_1,
        },
    )
    assert p1_resp.status_code == 201, p1_resp.text
    p1 = p1_resp.json()
    assert p1["paid_this_month"] == "2000.00"
    assert p1["pending_balance"] == "3000.00"
    assert p1["fee_status"] == "partial"
    assert p1["idempotent_replay"] is False
    assert p1["payment"]["source"] == "web"
    assert len(webhook_calls) == 1
    assert webhook_calls[0][1]["plan_name"] == "Full Science"
    assert webhook_calls[0][1]["pending_balance"] == "3000.00"

    # 3. Idempotent replay returns 200 with no duplicate insert & no extra webhook; mismatch returns 409
    replay_resp = client.post(
        "/api/v1/payments",
        headers=headers_a,
        json={
            "subscription_id": s1["id"],
            "amount": "2000.00",
            "payment_method": "cash",
            "note": "First installment",
            "idempotency_key": idem_1,
        },
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()["idempotent_replay"] is True
    assert replay_resp.json()["payment"]["id"] == p1["payment"]["id"]
    assert len(webhook_calls) == 1

    # Mismatched amount or payment_method -> 409
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers_a,
            json={
                "subscription_id": s1["id"],
                "amount": "1500.00",
                "payment_method": "cash",
                "note": "First installment",
                "idempotency_key": idem_1,
            },
        ).status_code
        == 409
    )
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers_a,
            json={
                "subscription_id": s1["id"],
                "amount": "2000.00",
                "payment_method": "bank_transfer",
                "note": "First installment",
                "idempotency_key": idem_1,
            },
        ).status_code
        == 409
    )

    # 4. Overpayment (> 3000.00) rejected with 400
    overpay_resp = client.post(
        "/api/v1/payments",
        headers=headers_a,
        json={"subscription_id": s1["id"], "amount": "3500.00"},
    )
    assert overpay_resp.status_code == 400

    # 5. Concurrent full-balance idempotency collision -> one 201 and one 200, same row, zero 400/500
    idem_full = f"web-{uuid.uuid4()}"

    def _submit_final_payment():
        with TestClient(app) as c_worker:
            return c_worker.post(
                "/api/v1/payments",
                headers=headers_a,
                json={
                    "subscription_id": s1["id"],
                    "amount": "3000.00",
                    "payment_method": "bank_transfer",
                    "note": "Final balance",
                    "idempotency_key": idem_full,
                },
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        f1 = pool.submit(_submit_final_payment)
        f2 = pool.submit(_submit_final_payment)
        concurrent_resps = [f1.result(), f2.result()]

    codes = sorted(r.status_code for r in concurrent_resps)
    assert codes == [200, 201], [f"{r.status_code}: {r.text}" for r in concurrent_resps]
    assert concurrent_resps[0].json()["payment"]["id"] == concurrent_resps[1].json()["payment"]["id"]
    for resp in concurrent_resps:
        body = resp.json()
        assert body["paid_this_month"] == "5000.00"
        assert body["pending_balance"] == "0.00"
        assert body["fee_status"] == "paid"

    # Any further payment when pending_balance == 0.00 rejected with 400
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers_a,
            json={"subscription_id": s1["id"], "amount": "1.00"},
        ).status_code
        == 400
    )

    # List payments reverse-chronological
    history = client.get(f"/api/v1/subscriptions/{s1['id']}/payments", headers=headers_a)
    assert history.status_code == 200
    hist_data = history.json()
    assert hist_data["fee_status"] == "paid"
    assert hist_data["can_record_payment"] is False
    assert [p["amount"] for p in hist_data["payments"]] == ["3000.00", "2000.00"]

    # 6. Current-month cancelled exit settlement: pay 2000 -> mark c2 inactive -> settle remaining 3000
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers_a,
            json={"subscription_id": s2["id"], "amount": "2000.00"},
        ).status_code
        == 201
    )
    assert (
        client.patch(
            f"/api/v1/customers/{c2['id']}",
            headers=headers_a,
            json={"status": "inactive", "cancellation_reason": "Leaving mid-month"},
        ).status_code
        == 200
    )
    assert (
        client.get(f"/api/v1/subscriptions/{s2['id']}/payments", headers=headers_a).json()[
            "can_record_payment"
        ]
        is True
    )

    exit_settle = client.post(
        "/api/v1/payments",
        headers=headers_a,
        json={"subscription_id": s2["id"], "amount": "3000.00", "note": "Exit settlement"},
    )
    assert exit_settle.status_code == 201, exit_settle.text
    assert exit_settle.json()["pending_balance"] == "0.00"
    assert exit_settle.json()["fee_status"] == "paid"
    assert (
        client.get(f"/api/v1/subscriptions/{s2['id']}/payments", headers=headers_a).json()[
            "can_record_payment"
        ]
        is False
    )

    # Prior-month cancelled subscription rejects payments (400) and reports 0.00 pending / non-recordable
    c3 = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Old Leave", "phone": "03001112288"},
    ).json()
    s3 = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c3["id"], "plan_id": plan["id"]},
    ).json()
    client.post(f"/api/v1/subscriptions/{s3['id']}/cancel", headers=headers_a)
    db = get_session_factory()()
    try:
        set_tenant_context(db, tenant_a)
        db.execute(
            text("UPDATE subscriptions SET cancelled_at = :old_dt WHERE id = :sid"),
            {"old_dt": date(2025, 1, 15), "sid": uuid.UUID(s3["id"])},
        )
        db.commit()
    finally:
        db.close()

    assert (
        client.post(
            "/api/v1/payments",
            headers=headers_a,
            json={"subscription_id": s3["id"], "amount": "1000.00"},
        ).status_code
        == 400
    )
    s3_ledger = client.get(f"/api/v1/subscriptions/{s3['id']}/payments", headers=headers_a).json()
    assert s3_ledger["pending_balance"] == "0.00"
    assert s3_ledger["can_record_payment"] is False

    # Grace-period due vs overdue boundary verified through /subscriptions/{id}/payments
    c4 = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={"full_name": "Grace Check", "phone": "03001112299"},
    ).json()
    s4 = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c4["id"], "plan_id": plan["id"]},
    ).json()
    local_today = get_tenant_local_today(tz_a)
    current_ym_day5 = local_today.replace(day=5)
    current_ym_day6 = local_today.replace(day=6)
    client.patch(
        "/api/v1/workspace",
        headers=headers_a,
        json={"grace_period_days": 5},
    )
    monkeypatch.setattr(
        "app.modules.payments.balance.get_tenant_local_today",
        lambda _tz: current_ym_day5,
    )
    assert (
        client.get(f"/api/v1/subscriptions/{s4['id']}/payments", headers=headers_a).json()[
            "fee_status"
        ]
        == "due"
    )
    monkeypatch.setattr(
        "app.modules.payments.balance.get_tenant_local_today",
        lambda _tz: current_ym_day6,
    )
    assert (
        client.get(f"/api/v1/subscriptions/{s4['id']}/payments", headers=headers_a).json()[
            "fee_status"
        ]
        == "overdue"
    )

    # 7. Cross-tenant RLS & idempotency_key isolation (Tenant B can use same idempotency_key)
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers_b,
            json={"subscription_id": s1["id"], "amount": "100.00"},
        ).status_code
        == 404
    )
    assert (
        client.get(
            f"/api/v1/subscriptions/{s1['id']}/payments",
            headers=headers_b,
        ).status_code
        == 404
    )
    plan_b = client.post(
        "/api/v1/plans",
        headers=headers_b,
        json={"name": "Plan B", "default_price": "2000.00"},
    ).json()
    cust_b = client.post(
        "/api/v1/customers",
        headers=headers_b,
        json={"full_name": "Student B", "phone": "03009998877"},
    ).json()
    sub_b = client.post(
        "/api/v1/subscriptions",
        headers=headers_b,
        json={"customer_id": cust_b["id"], "plan_id": plan_b["id"]},
    ).json()
    assert (
        client.post(
            "/api/v1/payments",
            headers=headers_b,
            json={
                "subscription_id": sub_b["id"],
                "amount": "1000.00",
                "idempotency_key": idem_1,
            },
        ).status_code
        == 201
    )
