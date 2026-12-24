from datetime import date, datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Payment(Base):
    """Append-only payment ledger row with composite tenant FKs."""

    __tablename__ = "payments"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "subscription_id", "customer_id"],
            [
                "subscriptions.tenant_id",
                "subscriptions.id",
                "subscriptions.customer_id",
            ],
            ondelete="RESTRICT",
            name="fk_payments_tenant_subscription",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_payments_tenant_customer",
        ),
        CheckConstraint("amount > 0", name="ck_payments_amount_positive"),
        CheckConstraint(
            "EXTRACT(DAY FROM billing_period) = 1",
            name="ck_payments_billing_period_first_of_month",
        ),
        CheckConstraint(
            "payment_method IN ('cash', 'bank_transfer', 'other')",
            name="ck_payments_method_valid",
        ),
        CheckConstraint(
            "source IN ('web', 'whatsapp')",
            name="ck_payments_source_valid",
        ),
        Index("ix_payments_tenant_sub_period", "tenant_id", "subscription_id", "billing_period"),
        Index("ix_payments_tenant_period_sub", "tenant_id", "billing_period", "subscription_id"),
        Index("ix_payments_tenant_paid_at", "tenant_id", "paid_at"),
        Index("ix_payments_subscription_id", "subscription_id"),
        Index("ix_payments_customer_id", "customer_id"),
        Index(
            "uq_payments_tenant_idempotency_key",
            "tenant_id",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        primary_key=True,
        server_default=text("gen_random_uuid()"),
    )
    tenant_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tenants.id", ondelete="RESTRICT"),
        nullable=False,
    )
    subscription_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    billing_period: Mapped[date] = mapped_column(Date, nullable=False)
    payment_method: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'cash'")
    )
    source: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'web'")
    )
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    paid_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
