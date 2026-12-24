"""Add composite tenant-scoped FKs, tenant.is_active, grace bounds, and unique WhatsApp number.

Revision ID: 0003_composite_fks_and_tenant_constraints
Revises: 0002_rls_and_index_hardening
Create Date: 2026-12-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0003_composite_fks_constraints"
down_revision: Union[str, Sequence[str], None] = "0002_rls_and_index_hardening"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "tenants",
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.text("true"),
            nullable=False,
        ),
    )
    op.drop_constraint("ck_tenants_grace_period_non_negative", "tenants", type_="check")
    op.create_check_constraint(
        "ck_tenants_grace_period_valid",
        "tenants",
        "grace_period_days >= 0 AND grace_period_days <= 28",
    )
    op.create_index(
        "uq_tenants_owner_whatsapp_number",
        "tenants",
        ["owner_whatsapp_number"],
        unique=True,
        postgresql_where=sa.text("owner_whatsapp_number IS NOT NULL"),
    )

    op.create_unique_constraint("uq_plans_tenant_id_id", "plans", ["tenant_id", "id"])
    op.create_unique_constraint("uq_customers_tenant_id_id", "customers", ["tenant_id", "id"])
    op.create_unique_constraint(
        "uq_subscriptions_tenant_id_id", "subscriptions", ["tenant_id", "id"]
    )

    op.drop_constraint("subscriptions_customer_id_fkey", "subscriptions", type_="foreignkey")
    op.drop_constraint("subscriptions_plan_id_fkey", "subscriptions", type_="foreignkey")
    op.create_foreign_key(
        "fk_subscriptions_tenant_customer",
        "subscriptions",
        "customers",
        ["tenant_id", "customer_id"],
        ["tenant_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_subscriptions_tenant_plan",
        "subscriptions",
        "plans",
        ["tenant_id", "plan_id"],
        ["tenant_id", "id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint("payments_subscription_id_fkey", "payments", type_="foreignkey")
    op.drop_constraint("payments_customer_id_fkey", "payments", type_="foreignkey")
    op.create_foreign_key(
        "fk_payments_tenant_subscription",
        "payments",
        "subscriptions",
        ["tenant_id", "subscription_id"],
        ["tenant_id", "id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "fk_payments_tenant_customer",
        "payments",
        "customers",
        ["tenant_id", "customer_id"],
        ["tenant_id", "id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint("fk_payments_tenant_customer", "payments", type_="foreignkey")
    op.drop_constraint("fk_payments_tenant_subscription", "payments", type_="foreignkey")
    op.create_foreign_key(
        "payments_customer_id_fkey",
        "payments",
        "customers",
        ["customer_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "payments_subscription_id_fkey",
        "payments",
        "subscriptions",
        ["subscription_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint("fk_subscriptions_tenant_plan", "subscriptions", type_="foreignkey")
    op.drop_constraint("fk_subscriptions_tenant_customer", "subscriptions", type_="foreignkey")
    op.create_foreign_key(
        "subscriptions_plan_id_fkey",
        "subscriptions",
        "plans",
        ["plan_id"],
        ["id"],
        ondelete="RESTRICT",
    )
    op.create_foreign_key(
        "subscriptions_customer_id_fkey",
        "subscriptions",
        "customers",
        ["customer_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    op.drop_constraint("uq_subscriptions_tenant_id_id", "subscriptions", type_="unique")
    op.drop_constraint("uq_customers_tenant_id_id", "customers", type_="unique")
    op.drop_constraint("uq_plans_tenant_id_id", "plans", type_="unique")

    op.drop_index("uq_tenants_owner_whatsapp_number", table_name="tenants")
    op.drop_constraint("ck_tenants_grace_period_valid", "tenants", type_="check")
    op.create_check_constraint(
        "ck_tenants_grace_period_non_negative",
        "tenants",
        "grace_period_days >= 0",
    )
    op.drop_column("tenants", "is_active")
