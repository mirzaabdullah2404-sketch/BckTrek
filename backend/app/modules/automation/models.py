from datetime import date, datetime
from typing import Any
import uuid

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class AutomationPendingPrompt(Base):
    """Short-lived disambiguation prompt (5-min TTL) for owner WhatsApp sibling choices."""

    __tablename__ = "automation_pending_prompts"
    __table_args__ = (
        CheckConstraint(
            "command_type IN ('PAID', 'PRICE', 'LEFT')",
            name="ck_automation_prompts_command_type_valid",
        ),
        Index(
            "ix_automation_pending_prompts_active",
            "tenant_id",
            "owner_phone",
            unique=True,
            postgresql_where=text("resolved_at IS NULL"),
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
    owner_phone: Mapped[str] = mapped_column(String(20), nullable=False)
    command_type: Mapped[str] = mapped_column(String(10), nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    candidates_json: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class ReminderLog(Base):
    """Deduplication log ensuring at most one daily WhatsApp reminder per customer per day."""

    __tablename__ = "reminder_logs"
    __table_args__ = (
        ForeignKeyConstraint(
            ["tenant_id", "customer_id"],
            ["customers.tenant_id", "customers.id"],
            ondelete="RESTRICT",
            name="fk_reminder_logs_tenant_customer",
        ),
        CheckConstraint(
            "EXTRACT(DAY FROM billing_period) = 1",
            name="ck_reminder_logs_billing_period_first",
        ),
        UniqueConstraint(
            "tenant_id",
            "customer_id",
            "billing_period",
            "sent_date",
            name="uq_reminder_logs_tenant_cust_period_date",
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
    customer_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    billing_period: Mapped[date] = mapped_column(Date, nullable=False)
    sent_date: Mapped[date] = mapped_column(Date, nullable=False)
    sent_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
