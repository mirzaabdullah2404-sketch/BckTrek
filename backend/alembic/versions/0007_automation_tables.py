"""Add automation_pending_prompts, reminder_logs, RLS policies, and tenant lookup functions.

Revision ID: 0007_automation_tables
Revises: 0006_dashboard_indexes
Create Date: 2026-12-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0007_automation_tables"
down_revision: Union[str, Sequence[str], None] = "0006_dashboard_indexes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "automation_pending_prompts",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("owner_phone", sa.String(length=20), nullable=False),
        sa.Column("command_type", sa.String(length=10), nullable=False),
        sa.Column("payload_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("candidates_json", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "command_type IN ('PAID', 'PRICE', 'LEFT')",
            name="ck_automation_prompts_command_type_valid",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_automation_pending_prompts_active",
        "automation_pending_prompts",
        ["tenant_id", "owner_phone"],
        unique=True,
        postgresql_where=sa.text("resolved_at IS NULL"),
    )

    op.create_table(
        "reminder_logs",
        sa.Column(
            "id",
            postgresql.UUID(as_uuid=True),
            server_default=sa.text("gen_random_uuid()"),
            nullable=False,
        ),
        sa.Column("tenant_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("customer_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("billing_period", sa.Date(), nullable=False),
        sa.Column("sent_date", sa.Date(), nullable=False),
        sa.Column(
            "sent_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "EXTRACT(DAY FROM billing_period) = 1",
            name="ck_reminder_logs_billing_period_first",
        ),
        sa.ForeignKeyConstraint(["tenant_id"], ["tenants.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_reminder_logs_tenant_customer",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "tenant_id",
            "customer_id",
            "billing_period",
            "sent_date",
            name="uq_reminder_logs_tenant_cust_period_date",
        ),
    )

    for table_name in ("automation_pending_prompts", "reminder_logs"):
        op.execute(f"ALTER TABLE {table_name} ENABLE ROW LEVEL SECURITY;")
        op.execute(f"ALTER TABLE {table_name} FORCE ROW LEVEL SECURITY;")
        op.execute(
            f"""
            CREATE POLICY tenant_isolation_{table_name} ON {table_name}
                USING (tenant_id = (SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid))
                WITH CHECK (tenant_id = (SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid));
            """
        )

    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
                GRANT SELECT, INSERT, UPDATE ON TABLE automation_pending_prompts TO app_user;
                GRANT SELECT, INSERT ON TABLE reminder_logs TO app_user;
            END IF;
        END
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION automation_get_tenant_by_whatsapp(p_phone TEXT)
        RETURNS UUID
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        DECLARE
            v_tenant_id UUID;
        BEGIN
            SELECT id
            INTO v_tenant_id
            FROM public.tenants
            WHERE owner_whatsapp_number = p_phone
              AND is_active = true
            LIMIT 1;
            RETURN v_tenant_id;
        END;
        $$;
        """
    )

    op.execute(
        """
        CREATE OR REPLACE FUNCTION automation_list_active_tenants()
        RETURNS TABLE(
            id UUID,
            business_name TEXT,
            currency VARCHAR,
            timezone VARCHAR,
            grace_period_days INTEGER
        )
        LANGUAGE plpgsql
        SECURITY DEFINER
        SET search_path = public, pg_temp
        AS $$
        BEGIN
            RETURN QUERY
            SELECT
                t.id,
                t.business_name,
                t.currency,
                t.timezone,
                t.grace_period_days
            FROM public.tenants AS t
            WHERE t.is_active = true
            ORDER BY t.created_at ASC;
        END;
        $$;
        """
    )

    op.execute(
        """
        REVOKE ALL ON FUNCTION automation_get_tenant_by_whatsapp(TEXT) FROM PUBLIC;
        REVOKE ALL ON FUNCTION automation_list_active_tenants() FROM PUBLIC;
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
                REVOKE EXECUTE ON FUNCTION automation_get_tenant_by_whatsapp(TEXT) FROM anon;
                REVOKE EXECUTE ON FUNCTION automation_list_active_tenants() FROM anon;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
                REVOKE EXECUTE ON FUNCTION automation_get_tenant_by_whatsapp(TEXT) FROM authenticated;
                REVOKE EXECUTE ON FUNCTION automation_list_active_tenants() FROM authenticated;
            END IF;
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'app_user') THEN
                GRANT EXECUTE ON FUNCTION automation_get_tenant_by_whatsapp(TEXT) TO app_user;
                GRANT EXECUTE ON FUNCTION automation_list_active_tenants() TO app_user;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    op.execute("DROP FUNCTION IF EXISTS automation_list_active_tenants();")
    op.execute("DROP FUNCTION IF EXISTS automation_get_tenant_by_whatsapp(TEXT);")
    op.drop_table("reminder_logs")
    op.drop_index(
        "ix_automation_pending_prompts_active",
        table_name="automation_pending_prompts",
        postgresql_where=sa.text("resolved_at IS NULL"),
    )
    op.drop_table("automation_pending_prompts")
