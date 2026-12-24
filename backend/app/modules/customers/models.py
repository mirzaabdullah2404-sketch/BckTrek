from datetime import datetime
import uuid

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class Customer(Base):
    """Student or member record. Phone indexes are non-unique to support siblings."""

    __tablename__ = "customers"
    __table_args__ = (
        UniqueConstraint("tenant_id", "id", name="uq_customers_tenant_id_id"),
        CheckConstraint(
            "char_length(btrim(full_name)) BETWEEN 1 AND 120",
            name="ck_customers_full_name_length",
        ),
        CheckConstraint(
            "phone ~ '^[0-9]{7,15}$'",
            name="ck_customers_phone_digits",
        ),
        CheckConstraint(
            "guardian_phone IS NULL OR guardian_phone ~ '^[0-9]{7,15}$'",
            name="ck_customers_guardian_phone_digits",
        ),
        CheckConstraint("status IN ('active', 'inactive')", name="ck_customers_status_valid"),
        Index("ix_customers_tenant_status", "tenant_id", "status"),
        Index("ix_customers_tenant_phone", "tenant_id", "phone"),
        Index("ix_customers_tenant_guardian_phone", "tenant_id", "guardian_phone"),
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
    full_name: Mapped[str] = mapped_column(Text, nullable=False)
    phone: Mapped[str] = mapped_column(String(20), nullable=False)
    guardian_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    guardian_phone: Mapped[str | None] = mapped_column(String(20), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default=text("'active'")
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
