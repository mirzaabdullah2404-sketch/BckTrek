"""Enforce plan name length, monthly billing_cycle_days=30, and unique active plan names.

Revision ID: 0004_plans_constraints
Revises: 0003_composite_fks_constraints
Create Date: 2026-12-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_plans_constraints"
down_revision: Union[str, Sequence[str], None] = "0003_composite_fks_constraints"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("ck_plans_billing_cycle_positive", "plans", type_="check")
    op.create_check_constraint(
        "ck_plans_billing_cycle_monthly",
        "plans",
        "billing_cycle_days = 30",
    )
    op.create_check_constraint(
        "ck_plans_name_length",
        "plans",
        "char_length(btrim(name)) BETWEEN 1 AND 120",
    )
    op.create_index(
        "uq_plans_tenant_active_name",
        "plans",
        ["tenant_id", sa.text("lower(name)")],
        unique=True,
        postgresql_where=sa.text("is_active = true"),
    )


def downgrade() -> None:
    op.drop_index("uq_plans_tenant_active_name", table_name="plans")
    op.drop_constraint("ck_plans_name_length", "plans", type_="check")
    op.drop_constraint("ck_plans_billing_cycle_monthly", "plans", type_="check")
    op.create_check_constraint(
        "ck_plans_billing_cycle_positive",
        "plans",
        "billing_cycle_days > 0",
    )
