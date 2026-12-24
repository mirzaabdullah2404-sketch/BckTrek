"""Add customers DB checks and 3-column composite FK on payments.

Revision ID: 0005_customers_and_payment_fk
Revises: 0004_plans_constraints
Create Date: 2026-12-24
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0005_customers_and_payment_fk"
down_revision: Union[str, Sequence[str], None] = "0004_plans_constraints"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_customers_full_name_length",
        "customers",
        "char_length(btrim(full_name)) BETWEEN 1 AND 120",
    )
    op.create_check_constraint(
        "ck_customers_phone_digits",
        "customers",
        "phone ~ '^[0-9]{7,15}$'",
    )
    op.create_check_constraint(
        "ck_customers_guardian_phone_digits",
        "customers",
        "guardian_phone IS NULL OR guardian_phone ~ '^[0-9]{7,15}$'",
    )

    op.create_unique_constraint(
        "uq_subscriptions_tenant_id_customer",
        "subscriptions",
        ["tenant_id", "id", "customer_id"],
    )
    op.drop_constraint("fk_payments_tenant_subscription", "payments", type_="foreignkey")
    op.create_foreign_key(
        "fk_payments_tenant_subscription",
        "payments",
        "subscriptions",
        ["tenant_id", "subscription_id", "customer_id"],
        ["tenant_id", "id", "customer_id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint("fk_payments_tenant_subscription", "payments", type_="foreignkey")
    op.create_foreign_key(
        "fk_payments_tenant_subscription",
        "payments",
        "subscriptions",
        ["tenant_id", "subscription_id"],
        ["tenant_id", "id"],
        ondelete="RESTRICT",
    )
    op.drop_constraint("uq_subscriptions_tenant_id_customer", "subscriptions", type_="unique")

    op.drop_constraint("ck_customers_guardian_phone_digits", "customers", type_="check")
    op.drop_constraint("ck_customers_phone_digits", "customers", type_="check")
    op.drop_constraint("ck_customers_full_name_length", "customers", type_="check")
