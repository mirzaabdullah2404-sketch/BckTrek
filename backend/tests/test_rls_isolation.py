from datetime import date
from decimal import Decimal
import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.database import get_session_factory, set_tenant_context


def _require_live_postgres():
    if os.getenv("RUN_DB_TESTS") != "1":
        pytest.skip("Set RUN_DB_TESTS=1 with a migrated PostgreSQL database to run RLS tests.")


@pytest.mark.integration
def test_app_role_cannot_bypass_rls() -> None:
    _require_live_postgres()
    db = get_session_factory()()
    try:
        row = db.execute(
            text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).mappings().one()
        assert row["rolsuper"] is False, "Runtime DB role must NOT be a superuser"
        assert row["rolbypassrls"] is False, "Runtime DB role must NOT have BYPASSRLS"
    finally:
        db.close()


@pytest.mark.integration
def test_rls_blocks_cross_tenant_reads_writes_fks_and_payment_mutation() -> None:
    _require_live_postgres()
    factory = get_session_factory()

    suffix = uuid.uuid4().hex[:8]
    db_auth = factory()
    try:
        tenant_a = db_auth.execute(
            text(
                "SELECT tenant_id FROM auth_register_tenant_owner(:biz, :email, :pw)"
            ),
            {
                "biz": f"Academy A {suffix}",
                "email": f"a-{suffix}@example.com",
                "pw": "hashed-pw",
            },
        ).scalar_one()

        tenant_b = db_auth.execute(
            text(
                "SELECT tenant_id FROM auth_register_tenant_owner(:biz, :email, :pw)"
            ),
            {
                "biz": f"Academy B {suffix}",
                "email": f"b-{suffix}@example.com",
                "pw": "hashed-pw",
            },
        ).scalar_one()
        db_auth.commit()
    finally:
        db_auth.close()

    # Tenant A creates plan, customer, subscription, and payment
    db_a = factory()
    try:
        set_tenant_context(db_a, tenant_a)
        plan_id = db_a.execute(
            text(
                "INSERT INTO plans (tenant_id, name, default_price) "
                "VALUES (:tid, 'Monthly Tuition', 5000.00) RETURNING id"
            ),
            {"tid": tenant_a},
        ).scalar_one()
        customer_id = db_a.execute(
            text(
                "INSERT INTO customers (tenant_id, full_name, phone) "
                "VALUES (:tid, 'Ali Khan', '923001112233') RETURNING id"
            ),
            {"tid": tenant_a},
        ).scalar_one()
        sub_id = db_a.execute(
            text(
                "INSERT INTO subscriptions (tenant_id, customer_id, plan_id, agreed_price) "
                "VALUES (:tid, :cid, :pid, 5000.00) RETURNING id"
            ),
            {"tid": tenant_a, "cid": customer_id, "pid": plan_id},
        ).scalar_one()
        payment_id = db_a.execute(
            text(
                "INSERT INTO payments (tenant_id, subscription_id, customer_id, amount, billing_period) "
                "VALUES (:tid, :sid, :cid, :amt, :period) RETURNING id"
            ),
            {
                "tid": tenant_a,
                "sid": sub_id,
                "cid": customer_id,
                "amt": Decimal("2000.00"),
                "period": date(2026, 12, 1),
            },
        ).scalar_one()
        db_a.commit()
    finally:
        db_a.close()

    # Tenant B queries customers WITHOUT a WHERE tenant_id filter -> must see 0 rows
    db_b = factory()
    try:
        set_tenant_context(db_b, tenant_b)
        rows = db_b.execute(text("SELECT id FROM customers")).all()
        assert rows == []

        # Tenant B cannot insert a row claiming Tenant A's tenant_id
        with pytest.raises(DBAPIError):
            db_b.execute(
                text(
                    "INSERT INTO customers (tenant_id, full_name, phone) "
                    "VALUES (:tid, 'Intruder', '923009999999')"
                ),
                {"tid": tenant_a},
            )
        db_b.rollback()

        # Composite FK blocks Tenant B from linking its own subscription to Tenant A's customer/plan
        with pytest.raises(DBAPIError):
            db_b.execute(
                text(
                    "INSERT INTO subscriptions (tenant_id, customer_id, plan_id, agreed_price) "
                    "VALUES (:tid, :cid, :pid, 5000.00)"
                ),
                {"tid": tenant_b, "cid": customer_id, "pid": plan_id},
            )
        db_b.rollback()
    finally:
        db_b.close()

    # Tenant A cannot UPDATE or DELETE payments (append-only enforcement)
    db_a2 = factory()
    try:
        set_tenant_context(db_a2, tenant_a)
        with pytest.raises(DBAPIError):
            db_a2.execute(
                text("UPDATE payments SET amount = 1.00 WHERE id = :pid"),
                {"pid": payment_id},
            )
        db_a2.rollback()

        with pytest.raises(DBAPIError):
            db_a2.execute(
                text("DELETE FROM payments WHERE id = :pid"),
                {"pid": payment_id},
            )
        db_a2.rollback()
    finally:
        db_a2.close()

    # Unscoped connection from pool must have no leftover app.current_tenant_id
    db_plain = factory()
    try:
        setting = db_plain.execute(
            text("SELECT NULLIF(current_setting('app.current_tenant_id', true), '')")
        ).scalar_one()
        assert setting is None
        assert db_plain.execute(text("SELECT id FROM customers")).all() == []
    finally:
        db_plain.close()
