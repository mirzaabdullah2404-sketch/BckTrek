"""Add dashboard composite indexes on payments and cancelled subscriptions.

Revision ID: 0006_dashboard_indexes
Revises: 0005_customers_and_payment_fk
Create Date: 2026-12-24
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_dashboard_indexes"
down_revision: Union[str, Sequence[str], None] = "0005_customers_and_payment_fk"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "ix_payments_tenant_period_sub",
        "payments",
        ["tenant_id", "billing_period", "subscription_id"],
        unique=False,
    )
    op.create_index(
        "ix_subscriptions_tenant_cancelled_at",
        "subscriptions",
        ["tenant_id", "cancelled_at"],
        unique=False,
        postgresql_where=sa.text("status = 'cancelled'"),
    )


def downgrade() -> None:
    op.drop_index(
        "ix_subscriptions_tenant_cancelled_at",
        table_name="subscriptions",
        postgresql_where=sa.text("status = 'cancelled'"),
    )
    op.drop_index("ix_payments_tenant_period_sub", table_name="payments")
