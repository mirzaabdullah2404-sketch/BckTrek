from datetime import datetime
from decimal import Decimal
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

ACTIVE_SUBSCRIPTION_STATUSES = ("active", "past_due")


class Subscription(Base):
    """Customer-to-plan enrollment with locked agreed_price and composite tenant FKs."""

    __tablename__ = "subscriptions"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_subscriptions_tenant_id_id"),
        UniqueConstraint(
            "tenant_id",
            "id",
            "customer_id",
            name="uq_subscriptions_tenant_id_customer",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_subscriptions_tenant_customer",
        ),
        ForeignKeyConstraint(
            ["tenant_id", "plan_id"],
            ["plans.tenant_id", "plans.id"],
            ondelete="RESTRICT",
            name="fk_subscriptions_tenant_plan",
        ),
        CheckConstraint("agreed_price >= 0", name="ck_subscriptions_agreed_price_non_negative"),
        CheckConstraint("billing_anchor_day = 1", name="ck_subscriptions_anchor_day_one"),
        CheckConstraint(
            "status IN ('active', 'past_due', 'expired', 'cancelled')",
            name="ck_subscriptions_status_valid",
        ),
        Index(
            "uq_subscriptions_one_active_per_customer",
            "tenant_id",
            "customer_id",
            unique=True,
            postgresql_where=text("status IN ('active', 'past_due')"),
        ),
        Index("ix_subscriptions_tenant_status", "tenant_id", "status"),
        Index(
            "ix_subscriptions_tenant_cancelled_at",
            "tenant_id",
            "cancelled_at",
            postgresql_where=text("status = 'cancelled'"),
        ),
        Index("ix_subscriptions_customer_id", "customer_id"),
        Index("ix_subscriptions_plan_id", "plan_id"),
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
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    plan_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    agreed_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    discount_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    billing_anchor_day: Mapped[int] = mapped_column(
        Integer, nullable=False, server_default=text("1")
    )
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'active'")
    )
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
