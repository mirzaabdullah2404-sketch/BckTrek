"""Harden RLS policies with initplan SELECT wrapper, lock down RPC exposure, and index FKs.

Revision ID: 0002_rls_and_index_hardening
Revises: 0001_initial_schema
Create Date: 2026-12-24
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0002_rls_and_index_hardening"
down_revision: Union[str, Sequence[str], None] = "0001_initial_schema"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index("ix_subscriptions_customer_id", "subscriptions", ["customer_id"], unique=False)
    op.create_index("ix_subscriptions_plan_id", "subscriptions", ["plan_id"], unique=False)
    op.create_index("ix_payments_subscription_id", "payments", ["subscription_id"], unique=False)
    op.create_index("ix_payments_customer_id", "payments", ["customer_id"], unique=False)

    op.execute("DROP POLICY IF EXISTS tenant_isolation_tenants ON tenants;")
    op.execute(
        """
        CREATE POLICY tenant_isolation_tenants ON tenants
            USING (id = (SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid))
            WITH CHECK (id = (SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid));
        """
    )

    for table_name in ("users", "plans", "customers", "subscriptions"):
        op.execute(f"DROP POLICY IF EXISTS tenant_isolation_{table_name} ON {table_name};")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{table_name} ON {table_name}
                USING (tenant_id = (SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid))
                WITH CHECK (tenant_id = (SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid));
            """
        )

    op.execute("DROP POLICY IF EXISTS tenant_select_payments ON payments;")
    op.execute(
        """
        CREATE POLICY tenant_select_payments ON payments
            FOR SELECT
            USING (tenant_id = (SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid));
        """
    )
    op.execute("DROP POLICY IF EXISTS tenant_insert_payments ON payments;")
    op.execute(
        """
        CREATE POLICY tenant_insert_payments ON payments
            FOR INSERT
            WITH CHECK (tenant_id = (SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid));
        """
    )

    # Lock down SECURITY DEFINER functions from public/anon/authenticated PostgREST access
    op.execute(
        """
        REVOKE ALL ON FUNCTION auth_register_tenant_owner(TEXT, TEXT, TEXT, VARCHAR, VARCHAR, VARCHAR)
            FROM PUBLIC;
        REVOKE ALL ON FUNCTION auth_get_user_by_email(TEXT)
            FROM PUBLIC;
        """
    )
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                REVOKE EXECUTE ON FUNCTION auth_register_tenant_owner(TEXT, TEXT, TEXT, VARCHAR, VARCHAR, VARCHAR) FROM anon;
                REVOKE EXECUTE ON FUNCTION auth_get_user_by_email(TEXT) FROM anon;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                REVOKE EXECUTE ON FUNCTION auth_register_tenant_owner(TEXT, TEXT, TEXT, VARCHAR, VARCHAR, VARCHAR) FROM authenticated;
                REVOKE EXECUTE ON FUNCTION auth_get_user_by_email(TEXT) FROM authenticated;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
                GRANT EXECUTE ON FUNCTION auth_register_tenant_owner(TEXT, TEXT, TEXT, VARCHAR, VARCHAR, VARCHAR) TO app_user;
                GRANT EXECUTE ON FUNCTION auth_get_user_by_email(TEXT) TO app_user;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.drop_index("ix_payments_customer_id", table_name="payments")
    op.drop_index("ix_payments_subscription_id", table_name="payments")
    op.drop_index("ix_subscriptions_plan_id", table_name="subscriptions")
    op.drop_index("ix_subscriptions_customer_id", table_name="subscriptions")
