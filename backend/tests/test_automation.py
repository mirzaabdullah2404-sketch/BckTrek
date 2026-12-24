from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
import os
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.config import get_settings
from app.core.database import get_session_factory, set_tenant_context
from app.main import app
from app.modules.payments.balance import get_tenant_local_today


def _require_live_postgres() -> None:
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 with a migrated PostgreSQL database to run automation tests.")


def test_automation_secret_enforcement_and_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    client = TestClient(app)
    base_settings = get_settings()

    # Unset secret -> 503 fail closed on all automation endpoints
    monkeypatch.setattr(
        "app.modules.automation.service.get_settings",
        lambda: base_settings.model_copy(update={"AUTOMATION_SECRET": None}),
    )
    assert (
        client.post(
            "/api/v1/automation/commands/parse-and-execute",
            json={
                "owner_whatsapp_number": "03001112233",
                "whatsapp_message_id": "wamid-1",
                "message_text": "PAID 03001112233 500",
            },
        ).status_code
        == 503
    )
    assert client.get("/api/v1/automation/reminders/due").status_code == 503
    assert (
        client.post(
            "/api/v1/automation/reminders/mark-sent",
            json={
                "tenant_id": str(uuid.uuid4()),
                "customer_id": str(uuid.uuid4()),
                "billing_period": "2026-12-01",
                "sent_date": "2026-12-06",
            },
        ).status_code
        == 503
    )

    # Configured secret -> missing or wrong header -> 401
    monkeypatch.setattr(
        "app.modules.automation.service.get_settings",
        lambda: base_settings.model_copy(update={"AUTOMATION_SECRET": "top-secret-automation-123"}),
    )
    assert (
        client.get("/api/v1/automation/reminders/due", headers={"X-Automation-Secret": "wrong"})
        .status_code
        == 401
    )
    assert client.get("/api/v1/automation/reminders/due").status_code == 401

    # Schema validation (invalid phone / non-1st billing_period) -> 422
    headers = {"X-Automation-Secret": "top-secret-automation-123"}
    assert (
        client.post(
            "/api/v1/automation/commands/parse-and-execute",
            headers=headers,
            json={
                "owner_whatsapp_number": "12",
                "whatsapp_message_id": "wamid-1",
                "message_text": "PAID 03001112233 500",
            },
        ).status_code
        == 422
    )
    assert (
        client.post(
            "/api/v1/automation/reminders/mark-sent",
            headers=headers,
            json={
                "tenant_id": str(uuid.uuid4()),
                "customer_id": str(uuid.uuid4()),
                "billing_period": "2026-12-15",
                "sent_date": "2026-12-15",
            },
        ).status_code
        == 422
    )


def test_n8n_workflow_exports_exist_and_are_valid_json() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    for name in ("inbound_commands.json", "daily_reminders.json", "sheets_sync.json"):
        wf_path = repo_root / "n8n" / name
        assert wf_path.is_file(), f"Missing workflow file: {wf_path}"
        parsed = json.loads(wf_path.read_text(encoding="utf-8"))
        assert isinstance(parsed["nodes"], list) and len(parsed["nodes"]) >= 3
        for node in parsed["nodes"]:
            if node.get("type") == "n8n-nodes-base.if":
                assert "conditions" in node["parameters"]["conditions"]

    inbound = (repo_root / "n8n" / "inbound_commands.json").read_text(encoding="utf-8")
    assert "$json.body.from" in inbound
    assert "$json.body.message_id" in inbound
    assert "$json.body.text" in inbound


@pytest.mark.integration
def test_automation_commands_siblings_idempotency_reminders_and_rls(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _require_live_postgres()
    client = TestClient(app)
    suffix = uuid.uuid4().hex[:8]
    password = "StrongPassword123!"
    secret_val = "live-test-automation-secret-value"
    base_settings = get_settings()

    monkeypatch.setattr(
        "app.modules.automation.service.get_settings",
        lambda: base_settings.model_copy(update={"AUTOMATION_SECRET": secret_val}),
    )
    auto_headers = {"X-Automation-Secret": secret_val}

    owner_phone_a = f"0300{int(suffix[:7], 16) % 10000000:07d}"
    owner_phone_b = f"0301{int(suffix[:7], 16) % 10000000:07d}"

    reg_a = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Auto Academy A {suffix}",
            "email": f"auto-a-{suffix}@example.com",
            "password": password,
            "currency": "PKR",
            "timezone": "Asia/Karachi",
            "owner_whatsapp_number": owner_phone_a,
        },
    )
    assert reg_a.status_code == 201, reg_a.text
    headers_a = {"Authorization": f"Bearer {reg_a.json()['access_token']}"}
    tenant_a = uuid.UUID(reg_a.json()["workspace"]["id"])
    tz_a = reg_a.json()["workspace"]["timezone"]

    reg_b = client.post(
        "/api/v1/auth/register",
        json={
            "business_name": f"Auto Academy B {suffix}",
            "email": f"auto-b-{suffix}@example.com",
            "password": password,
            "owner_whatsapp_number": owner_phone_b,
        },
    )
    assert reg_b.status_code == 201
    headers_b = {"Authorization": f"Bearer {reg_b.json()['access_token']}"}
    tenant_b = uuid.UUID(reg_b.json()["workspace"]["id"])

    plan = client.post(
        "/api/v1/plans",
        headers=headers_a,
        json={"name": "Monthly Standard", "default_price": "5000.00"},
    ).json()

    # Single student + 2 siblings sharing guardian phone
    c_ali = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={
            "full_name": "Ali Solo",
            "phone": "03001119991",
            "guardian_phone": "03009991111",
        },
    ).json()
    c_sib1 = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={
            "full_name": "Bilal Sibling",
            "phone": "03002220001",
            "guardian_phone": "03008887777",
        },
    ).json()
    c_sib2 = client.post(
        "/api/v1/customers",
        headers=headers_a,
        json={
            "full_name": "Zainab Sibling",
            "phone": "03002220002",
            "guardian_phone": "03008887777",
        },
    ).json()

    s_ali = client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_ali["id"], "plan_id": plan["id"]},
    ).json()
    client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_sib1["id"], "plan_id": plan["id"]},
    )
    client.post(
        "/api/v1/subscriptions",
        headers=headers_a,
        json={"customer_id": c_sib2["id"], "plan_id": plan["id"]},
    )

    # Tenant B student for cross-tenant protection checks
    plan_b = client.post(
        "/api/v1/plans",
        headers=headers_b,
        json={"name": "Tenant B Plan", "default_price": "1000.00"},
    ).json()
    c_b = client.post(
        "/api/v1/customers",
        headers=headers_b,
        json={"full_name": "Tenant B Student", "phone": "03005559999"},
    ).json()
    client.post(
        "/api/v1/subscriptions",
        headers=headers_b,
        json={"customer_id": c_b["id"], "plan_id": plan_b["id"]},
    )

    # 1. Unmatched / non-owner WhatsApp -> 403
    assert (
        client.post(
            "/api/v1/automation/commands/parse-and-execute",
            headers=auto_headers,
            json={
                "owner_whatsapp_number": "03009998888",
                "whatsapp_message_id": "wamid-non-owner",
                "message_text": "PAID 03001119991 1000",
            },
        ).status_code
        == 403
    )

    # 2. PAID command + Sheets webhook background dispatch + idempotent replay
    sheets_calls: list[dict] = []
    monkeypatch.setattr(
        "app.modules.payments.service.get_settings",
        lambda: base_settings.model_copy(
            update={"SHEETS_SYNC_WEBHOOK_URL": "http://localhost:5678/webhook/payments"}
        ),
    )
    monkeypatch.setattr(
        "app.modules.payments.service.dispatch_sheets_sync",
        lambda _url, body: sheets_calls.append(body),
    )

    paid_resp = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-paid-1",
            "message_text": "PAID 03001119991 2000",
        },
    )
    assert paid_resp.status_code == 200, paid_resp.text
    pr = paid_resp.json()
    assert pr["ok"] is True
    assert pr["status"] == "executed"
    assert pr["command_type"] == "PAID"
    assert pr["recipient_phone"] == "923009991111"
    assert "PKR 2000.00" in pr["receipt_text"]
    assert "PKR 3000.00" in pr["receipt_text"]
    assert len(sheets_calls) == 1
    assert sheets_calls[0]["source"] == "whatsapp"

    replay_resp = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-paid-1",
            "message_text": "PAID 03001119991 2000",
        },
    )
    assert replay_resp.status_code == 200
    assert replay_resp.json()["status"] == "idempotent_replay"
    assert replay_resp.json()["receipt_text"] is None
    assert len(sheets_calls) == 1

    # 3. PRICE command with maxsplit=3 note
    price_resp = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-price-1",
            "message_text": "PRICE 03001119991 4500 Merit discount",
        },
    )
    assert price_resp.status_code == 200
    assert price_resp.json()["status"] == "executed"
    sub_detail = client.get(f"/api/v1/subscriptions/{s_ali['id']}/payments", headers=headers_a).json()
    assert sub_detail["agreed_price"] == "4500.00"
    assert sub_detail["pending_balance"] == "2500.00"

    # PRICE without [note] preserves existing discount_note
    price_keep_note = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-price-keep-note",
            "message_text": "PRICE 03001119991 4000",
        },
    )
    assert price_keep_note.status_code == 200
    assert price_keep_note.json()["status"] == "executed"
    sub_after_keep = client.get(
        f"/api/v1/subscriptions?customer_id={c_ali['id']}", headers=headers_a
    ).json()[0]
    assert sub_after_keep["agreed_price"] == "4000.00"
    assert sub_after_keep["discount_note"] == "Merit discount"

    # Invalid/overlength commands return clean AutomationCommandResponse (no 500)
    assert (
        client.post(
            "/api/v1/automation/commands/parse-and-execute",
            headers=auto_headers,
            json={
                "owner_whatsapp_number": owner_phone_a,
                "whatsapp_message_id": "wamid-bad-cmd",
                "message_text": "UNKNOWN 03001119991",
            },
        ).json()["status"]
        == "invalid_command"
    )
    assert (
        client.post(
            "/api/v1/automation/commands/parse-and-execute",
            headers=auto_headers,
            json={
                "owner_whatsapp_number": owner_phone_a,
                "whatsapp_message_id": "wamid-long-note",
                "message_text": f"PRICE 03001119991 4000 {'x' * 505}",
            },
        ).json()["status"]
        == "invalid_command"
    )
    assert (
        client.post(
            "/api/v1/automation/commands/parse-and-execute",
            headers=auto_headers,
            json={
                "owner_whatsapp_number": owner_phone_a,
                "whatsapp_message_id": "wamid-cross-tenant-phone",
                "message_text": "PAID 03005559999 500",
            },
        ).json()["status"]
        == "not_found"
    )

    # 4. Sibling disambiguation + choice "2" + double-reply rejection
    sib_prompt = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-sib-ask",
            "message_text": "PAID 03008887777 1500",
        },
    )
    assert sib_prompt.status_code == 200
    sp = sib_prompt.json()
    assert sp["status"] == "disambiguation_required"
    assert "1. Bilal Sibling" in sp["reply_text"]
    assert "2. Zainab Sibling" in sp["reply_text"]

    pick_2 = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-sib-pick2",
            "message_text": "2",
        },
    )
    assert pick_2.status_code == 200
    p2j = pick_2.json()
    assert p2j["status"] == "executed"
    assert p2j["customer_id"] == c_sib2["id"]
    assert p2j["recipient_phone"] == "923008887777"

    # Double reply "1" must not execute twice
    double_pick = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-sib-double",
            "message_text": "1",
        },
    )
    assert double_pick.status_code == 200
    assert double_pick.json()["status"] == "not_found"

    # Expired prompt rejected + sending a new command invalidates previous prompt
    sib_left_prompt = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-sib-expire-ask",
            "message_text": "LEFT 03008887777 Leaving academy",
        },
    ).json()
    db = get_session_factory()()
    try:
        set_tenant_context(db, tenant_a)
        db.execute(
            text("UPDATE automation_pending_prompts SET expires_at = :old WHERE id = :pid"),
            {
                "old": datetime.now(UTC) - timedelta(minutes=1),
                "pid": uuid.UUID(sib_left_prompt["pending_prompt_id"]),
            },
        )
        db.commit()
    finally:
        db.close()

    expired_reply = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-sib-expire-pick",
            "message_text": "1",
        },
    )
    assert expired_reply.status_code == 200
    assert expired_reply.json()["status"] == "invalid_command"

    # Create fresh sibling prompt, then send LEFT command for Ali -> old sibling prompt invalidated
    client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-sib-cancel-ask",
            "message_text": "PRICE 03008887777 3500",
        },
    )
    left_ali = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-left-ali",
            "message_text": "LEFT 03001119991 Graduated honors",
        },
    )
    assert left_ali.status_code == 200
    assert left_ali.json()["status"] == "executed"
    assert client.get(f"/api/v1/customers/{c_ali['id']}", headers=headers_a).json()["status"] == "inactive"

    stale_pick = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-sib-stale",
            "message_text": "1",
        },
    )
    assert stale_pick.json()["status"] == "not_found"

    # 4b. Deactivated student with unpaid current-month exit balance (Ali left with 2000 pending)
    # Reminders include unpaid exit balance, AND PAID command can settle Ali's exit balance!
    # 5. Daily reminders: hour gate (9 vs 10), grace gate (day 5 vs day 6), exit balance inclusion, mark-sent dedup
    real_today = get_tenant_local_today(tz_a)
    current_period = real_today.replace(day=1)
    day_5_hour_10 = datetime(current_period.year, current_period.month, 5, 10, 0, 0)
    hour_9_dt = datetime(current_period.year, current_period.month, 6, 9, 0, 0)
    hour_10_dt = datetime(current_period.year, current_period.month, 6, 10, 0, 0)

    monkeypatch.setattr("app.modules.automation.service.get_tenant_local_now", lambda _tz: day_5_hour_10)
    assert [
        item
        for item in client.get("/api/v1/automation/reminders/due", headers=auto_headers).json()
        if item["tenant_id"] == str(tenant_a)
    ] == []

    monkeypatch.setattr("app.modules.automation.service.get_tenant_local_now", lambda _tz: hour_9_dt)
    assert client.get("/api/v1/automation/reminders/due", headers=auto_headers).json() == []

    monkeypatch.setattr("app.modules.automation.service.get_tenant_local_now", lambda _tz: hour_10_dt)
    due_list = client.get("/api/v1/automation/reminders/due", headers=auto_headers).json()
    tenant_a_due = [item for item in due_list if item["tenant_id"] == str(tenant_a)]
    assert {item["customer_id"] for item in tenant_a_due} == {
        c_ali["id"],
        c_sib1["id"],
        c_sib2["id"],
    }
    by_cust = {item["customer_id"]: item for item in tenant_a_due}
    assert by_cust[c_ali["id"]]["pending_balance"] == "2000.00"
    assert by_cust[c_sib1["id"]]["pending_balance"] == "5000.00"
    assert by_cust[c_sib2["id"]]["pending_balance"] == "3500.00"
    assert by_cust[c_sib1["id"]]["recipient_phone"] == "923008887777"

    # Settle deactivated former student Ali's exit balance via WhatsApp PAID!
    settle_ali = client.post(
        "/api/v1/automation/commands/parse-and-execute",
        headers=auto_headers,
        json={
            "owner_whatsapp_number": owner_phone_a,
            "whatsapp_message_id": "wamid-settle-ali-exit",
            "message_text": "PAID 03001119991 2000",
        },
    )
    assert settle_ali.status_code == 200
    assert settle_ali.json()["status"] == "executed"

    # Direct PostgreSQL RLS verification on automation_pending_prompts & reminder_logs
    mark_payload = [
        {
            "tenant_id": item["tenant_id"],
            "customer_id": item["customer_id"],
            "billing_period": item["billing_period"],
            "sent_date": item["sent_date"],
        }
        for item in tenant_a_due
    ]
    mark_1 = client.post(
        "/api/v1/automation/reminders/mark-sent", headers=auto_headers, json=mark_payload
    )
    assert mark_1.status_code == 200
    assert mark_1.json() == {"inserted_count": 3, "skipped_duplicates": 0}

    db = get_session_factory()()
    try:
        # Unscoped session sees 0 rows in both automation tables
        assert (
            db.execute(text("SELECT COUNT(*) FROM public.automation_pending_prompts")).scalar_one()
            == 0
        )
        assert db.execute(text("SELECT COUNT(*) FROM public.reminder_logs")).scalar_one() == 0

        # Tenant B session cannot read Tenant A's automation rows or spoof insert
        set_tenant_context(db, tenant_b)
        assert (
            db.execute(text("SELECT COUNT(*) FROM public.automation_pending_prompts")).scalar_one()
            == 0
        )
        assert db.execute(text("SELECT COUNT(*) FROM public.reminder_logs")).scalar_one() == 0
        with pytest.raises(DBAPIError):
            db.execute(
                text(
                    "INSERT INTO public.reminder_logs "
                    "(tenant_id, customer_id, billing_period, sent_date) "
                    "VALUES (:tid, :cid, :bp, :sd)"
                ),
                {
                    "tid": tenant_a,
                    "cid": uuid.UUID(c_sib1["id"]),
                    "bp": current_period,
                    "sd": hour_10_dt.date(),
                },
            )
        db.rollback()
    finally:
        db.close()

    # Repeat mark-sent -> idempotent skip; GET /reminders/due -> empty for Tenant A
    mark_2 = client.post(
        "/api/v1/automation/reminders/mark-sent", headers=auto_headers, json=mark_payload[0]
    )
    assert mark_2.status_code == 200
    assert mark_2.json() == {"inserted_count": 0, "skipped_duplicates": 1}

    due_after = [
        item
        for item in client.get("/api/v1/automation/reminders/due", headers=auto_headers).json()
        if item["tenant_id"] == str(tenant_a)
    ]
    assert due_after == []

    # Cross-tenant spoof in mark-sent (Tenant A + Tenant B's customer) rejected cleanly (404)
    assert (
        client.post(
            "/api/v1/automation/reminders/mark-sent",
            headers=auto_headers,
            json={
                "tenant_id": str(tenant_a),
                "customer_id": c_b["id"],
                "billing_period": current_period.isoformat(),
                "sent_date": hour_10_dt.date().isoformat(),
            },
        ).status_code
        == 404
    )

    # Deactivated tenant rejected on command webhook & excluded from reminders/due
    db = get_session_factory()()
    try:
        set_tenant_context(db, tenant_b)
        db.execute(
            text("UPDATE public.tenants SET is_active = false WHERE id = :tid"),
            {"tid": tenant_b},
        )
        db.commit()
    finally:
        db.close()

    assert (
        client.post(
            "/api/v1/automation/commands/parse-and-execute",
            headers=auto_headers,
            json={
                "owner_whatsapp_number": owner_phone_b,
                "whatsapp_message_id": "wamid-inactive-b",
                "message_text": "PAID 03005559999 500",
            },
        ).status_code
        == 403
    )
    due_remaining = [
        item
        for item in client.get("/api/v1/automation/reminders/due", headers=auto_headers).json()
        if item["tenant_id"] == str(tenant_b)
    ]
    assert due_remaining == []
