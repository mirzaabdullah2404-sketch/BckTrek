"""Initial 6-table multi-tenant schema with PostgreSQL RLS and auth helpers.

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-23
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial_schema"
down_revision: Union[str, Sequence[str], None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tenants",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("business_name", sa.Text(), nullable=False),
        sa.Column(
            "currency",
            sa.String(length=10),
            server_default=sa.text("'PKR'"),
            nullable=False,
        ),
        sa.Column(
            "timezone",
            sa.String(length=64),
            server_default=sa.text("'Asia/Karachi'"),
            nullable=False,
        ),
        sa.Column("owner_whatsapp_number", sa.String(length=20), nullable=True),
        sa.Column(
            "grace_period_days",
            sa.Integer(),
            server_default=sa.text("5"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("grace_period_days >= 0", name="ck_tenants_grace_period_non_negative"),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "users",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("email", sa.Text(), nullable=False),
        sa.Column("password_hash", sa.Text(), nullable=False),
        sa.Column(
            "role",
            sa.String(length=20),
            server_default=sa.text("'owner'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("role IN ('owner')", name="ck_users_role_owner"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("email"),
    )
    op.create_index("ix_users_tenant_id", "users", ["tenant_id"], unique=False)

    op.create_table(
        "plans",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("default_price", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column(
            "billing_cycle_days",
            sa.Integer(),
            server_default=sa.text("30"),
            nullable=False,
        ),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("default_price >= 0", name="ck_plans_default_price_non_negative"),
        sa.CheckConstraint("billing_cycle_days > 0", name="ck_plans_billing_cycle_positive"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_plans_tenant_active", "plans", ["tenant_id", "is_active"], unique=False)

    op.create_table(
        "customers",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("full_name", sa.Text(), nullable=False),
        sa.Column("phone", sa.String(length=20), nullable=False),
        sa.Column("guardian_name", sa.Text(), nullable=True),
        sa.Column("guardian_phone", sa.String(length=20), nullable=True),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('active', 'inactive')", name="ck_customers_status_valid"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_customers_tenant_status", "customers", ["tenant_id", "status"], unique=False)
    op.create_index("ix_customers_tenant_phone", "customers", ["tenant_id", "phone"], unique=False)
    op.create_index(
        "ix_customers_tenant_guardian_phone",
        "customers",
        ["tenant_id", "guardian_phone"],
        unique=False,
    )

    op.create_table(
        "subscriptions",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("plan_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("agreed_price", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("discount_note", sa.Text(), nullable=True),
        sa.Column(
            "billing_anchor_day",
            sa.Integer(),
            server_default=sa.text("1"),
            nullable=False,
        ),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancellation_reason", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "agreed_price >= 0",
            name="ck_subscriptions_agreed_price_non_negative",
        ),
        sa.CheckConstraint("billing_anchor_day = 1", name="ck_subscriptions_anchor_day_one"),
        sa.CheckConstraint(
            "status IN ('active', 'past_due', 'expired', 'cancelled')",
            name="ck_subscriptions_status_valid",
        ),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["plan_id"], ["plans.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_subscriptions_one_active_per_customer",
        "subscriptions",
        ["tenant_id", "customer_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('active', 'past_due')"),
    )
    op.create_index(
        "ix_subscriptions_tenant_status",
        "subscriptions",
        ["tenant_id", "status"],
        unique=False,
    )

    op.create_table(
        "payments",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("subscription_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("billing_period", sa.Date(), nullable=False),
        sa.Column(
            "payment_method",
            sa.String(length=20),
            server_default=sa.text("'cash'"),
            nullable=False,
        ),
        sa.Column(
            "source",
            sa.String(length=20),
            server_default=sa.text("'web'"),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("idempotency_key", sa.String(length=128), nullable=True),
        sa.Column(
            "paid_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("amount > 0", name="ck_payments_amount_positive"),
        sa.CheckConstraint(
            "EXTRACT(DAY FROM billing_period) = 1",
            name="ck_payments_billing_period_first_of_month",
        ),
        sa.CheckConstraint(
            "payment_method IN ('cash', 'bank_transfer', 'other')",
            name="ck_payments_method_valid",
        ),
        sa.CheckConstraint("source IN ('web', 'whatsapp')", name="ck_payments_source_valid"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["subscription_id"], ["subscriptions.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_payments_tenant_sub_period",
        "payments",
        ["tenant_id", "subscription_id", "billing_period"],
        unique=False,
    )
    op.create_index("ix_payments_tenant_paid_at", "payments", ["tenant_id", "paid_at"], unique=False)
    op.create_index(
        "uq_payments_tenant_idempotency_key",
        "payments",
        ["tenant_id", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )

    # Row-Level Security (RLS) across all 6 tables
    op.execute("ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE tenants FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_isolation_tenants ON tenants
            USING (id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
            WITH CHECK (id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        """
    )

    for table_name in ("users", "plans", "customers", "subscriptions"):
        op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{table_name} ON {table_name}
                USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)
                WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
            """
        )

    # Payments table is append-only: SELECT and INSERT scoped to tenant, UPDATE/DELETE always denied
    op.execute("ALTER TABLE payments ENABLE ROW LEVEL SECURITY;")
    op.execute("ALTER TABLE payments FORCE ROW LEVEL SECURITY;")
    op.execute(
        """
        CREATE POLICY tenant_select_payments ON payments
            FOR SELECT
            USING (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        """
    )
    op.execute(
        """
        CREATE POLICY tenant_insert_payments ON payments
            FOR INSERT
            WITH CHECK (tenant_id = NULLIF(current_setting('app.current_tenant_id', true), '')::uuid);
        """
    )
    op.execute("CREATE POLICY deny_update_payments ON payments FOR UPDATE USING (false);")
    op.execute("CREATE POLICY deny_delete_payments ON payments FOR DELETE USING (false);")

    # Narrow SECURITY DEFINER functions for pre-auth registration & login lookup
    op.execute(
        """
        CREATE OR REPLACE FUNCTION auth_register_tenant_owner(
            p_business_name TEXT,
            p_email TEXT,
            p_password_hash TEXT,
            p_currency VARCHAR(10) DEFAULT 'PKR',
            p_timezone VARCHAR(64) DEFAULT 'Asia/Karachi',
            p_owner_whatsapp_number VARCHAR(20) DEFAULT NULL
        )
        RETURNS TABLE (tenant_id UUID, user_id UUID, role VARCHAR(20))
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_tenant_id UUID;
            v_user_id UUID;
        BEGIN
            INSERT INTO tenants (business_name, currency, timezone, owner_whatsapp_number)
            VALUES (p_business_name, p_currency, p_timezone, p_owner_whatsapp_number)
            RETURNING id INTO v_tenant_id;

            INSERT INTO users (tenant_id, email, password_hash, role)
            VALUES (v_tenant_id, LOWER(TRIM(p_email)), p_password_hash, 'owner')
            RETURNING id INTO v_user_id;

            RETURN QUERY SELECT v_tenant_id, v_user_id, 'owner'::VARCHAR(20);
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION auth_get_user_by_email(p_email TEXT)
        RETURNS TABLE (
            user_id UUID,
            tenant_id UUID,
            email TEXT,
            password_hash TEXT,
            role VARCHAR(20)
        )
        LANGUAGE sql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
            SELECT id, tenant_id, email, password_hash, role
            FROM users
            WHERE email = LOWER(TRIM(p_email))
            LIMIT 1;
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS auth_get_user_by_email(TEXT);")
    op.execute(
        "DROP FUNCTION IF EXISTS auth_register_tenant_owner(TEXT, TEXT, TEXT, VARCHAR, VARCHAR, VARCHAR);"
    )

    op.drop_index("uq_payments_tenant_idempotency_key", table_name="payments")
    op.drop_index("ix_payments_tenant_paid_at", table_name="payments")
    op.drop_index("ix_payments_tenant_sub_period", table_name="payments")
    op.drop_table("payments")

    op.drop_index("ix_subscriptions_tenant_status", table_name="subscriptions")
    op.drop_index("uq_subscriptions_one_active_per_customer", table_name="subscriptions")
    op.drop_table("subscriptions")

    op.drop_index("ix_customers_tenant_guardian_phone", table_name="customers")
    op.drop_index("ix_customers_tenant_phone", table_name="customers")
    op.drop_index("ix_customers_tenant_status", table_name="customers")
    op.drop_table("customers")

    op.drop_index("ix_plans_tenant_active", table_name="plans")
    op.drop_table("plans")

    op.drop_index("ix_users_tenant_id", table_name="users")
    op.drop_table("users")

    op.drop_table("tenants")
