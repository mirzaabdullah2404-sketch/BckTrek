from collections.abc import Generator
from typing import Annotated
import uuid

from fastapi import Depends
from sqlalchemy import Engine, create_engine, event, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings
from app.core.security import CurrentUserDep


class Base(DeclarativeBase):
    """Shared SQLAlchemy declarative base for all modules."""


class InactiveTenantError(Exception):
    """Raised when a request targets a deactivated or missing workspace."""


_engine: Engine | None = None
_session_factory: sessionmaker[Session] | None = None

_TENANT_CONTEXT_AND_ACTIVE_SQL = text(
    """
    WITH ctx AS MATERIALIZED (
        SELECT set_config('app.current_tenant_id', :tenant_id, true) AS tid
    )
    SELECT COALESCE(
        (SELECT is_active FROM public.tenants WHERE id = CAST(ctx.tid AS uuid)),
        false
    ) AS is_active
    FROM ctx
    """
)


def get_engine() -> Engine:
    """Return a singleton SQLAlchemy engine configured for the app DB role."""
    global _engine
    if _engine is None:
        settings = get_settings()
        connect_args = {}
        if settings.DB_PREPARE_THRESHOLD is None or settings.DB_PREPARE_THRESHOLD >= 0:
            connect_args["prepare_threshold"] = settings.DB_PREPARE_THRESHOLD
        _engine = create_engine(
            settings.DATABASE_URL,
            pool_pre_ping=True,
            pool_size=settings.DB_POOL_SIZE,
            max_overflow=settings.DB_MAX_OVERFLOW,
            pool_recycle=1800,
            connect_args=connect_args,
            future=True,
        )
    return _engine


def get_session_factory() -> sessionmaker[Session]:
    """Return a singleton sessionmaker bound to the app engine."""
    global _session_factory
    if _session_factory is None:
        _session_factory = sessionmaker(
            bind=get_engine(),
            autoflush=False,
            autocommit=False,
            expire_on_commit=False,
        )
    return _session_factory


def reset_db_state() -> None:
    """Dispose cached engine/session factory (useful in tests)."""
    global _engine, _session_factory
    if _engine is not None:
        _engine.dispose()
    _engine = None
    _session_factory = None


def set_tenant_context(db: Session, tenant_id: uuid.UUID) -> None:
    """Pin transaction-local PostgreSQL RLS context to the given tenant_id."""
    db.info["tenant_id"] = str(tenant_id)
    if db.in_transaction():
        is_active = db.execute(
            _TENANT_CONTEXT_AND_ACTIVE_SQL,
            {"tenant_id": str(tenant_id)},
        ).scalar_one()
        if not is_active:
            raise InactiveTenantError()


def get_pg_constraint_name(exc: IntegrityError) -> tuple[str | None, str | None]:
    """Extract (sqlstate, constraint_name) from a PostgreSQL psycopg IntegrityError."""
    orig = getattr(exc, "orig", None)
    sqlstate = getattr(orig, "sqlstate", None)
    constraint = getattr(getattr(orig, "diag", None), "constraint_name", None)
    return sqlstate, constraint


def is_unique_violation(exc: IntegrityError, constraint_name: str | None = None) -> bool:
    """Return True if exc is a PostgreSQL 23505 unique violation (optionally on constraint_name)."""
    sqlstate, constraint = get_pg_constraint_name(exc)
    if sqlstate != "23505":
        return False
    return constraint_name is None or constraint == constraint_name


@event.listens_for(Session, "after_begin")
def _apply_tenant_context_on_begin(session: Session, transaction, connection) -> None:
    """Apply transaction-local tenant RLS setting and enforce active workspace on transaction start."""
    tenant_id = session.info.get("tenant_id")
    if tenant_id and not transaction.nested:
        is_active = connection.execute(
            _TENANT_CONTEXT_AND_ACTIVE_SQL,
            {"tenant_id": tenant_id},
        ).scalar_one()
        if not is_active:
            raise InactiveTenantError()


def get_db() -> Generator[Session, None, None]:
    """Provide an unscoped DB session for health checks and SECURITY DEFINER auth calls."""
    db = get_session_factory()()
    try:
        yield db
        if db.in_transaction():
            db.commit()
    except Exception:
        if db.in_transaction():
            db.rollback()
        raise
    finally:
        db.info.pop("tenant_id", None)
        db.close()


def get_tenant_db(current_user: CurrentUserDep) -> Generator[Session, None, None]:
    """Provide a lazy DB session whose RLS context + active-tenant check run on first query."""
    db = get_session_factory()()
    db.info["tenant_id"] = str(current_user.tenant_id)
    try:
        yield db
        if db.in_transaction():
            db.commit()
    except Exception:
        if db.in_transaction():
            db.rollback()
        raise
    finally:
        db.info.pop("tenant_id", None)
        db.close()


DbDep = Annotated[Session, Depends(get_db)]
TenantDbDep = Annotated[Session, Depends(get_tenant_db)]
