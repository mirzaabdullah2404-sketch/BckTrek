from datetime import date, datetime
from decimal import Decimal
import uuid

from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from app.modules.auth.models import Tenant
from app.modules.customers.models import Customer
from app.modules.dashboard.schemas import (
    DashboardExitBalance,
    DashboardStudentRow,
    DashboardSummaryResponse,
    DashboardTab,
)
from app.modules.payments.balance import (
    compute_fee_status,
    compute_pending_balance,
    get_billing_period_utc_bounds,
    get_tenant_local_today,
    get_tenant_or_403,
    is_cancelled_in_current_period,
    paid_by_subscription_subquery,
)
from app.modules.payments.models import Payment
from app.modules.plans.models import Plan
from app.modules.subscriptions.models import ACTIVE_SUBSCRIPTION_STATUSES, Subscription


def _get_period_context(
    db: Session, tenant_id: uuid.UUID
) -> tuple[Tenant, date, date, datetime, datetime]:
    tenant = get_tenant_or_403(db, tenant_id)
    local_today = get_tenant_local_today(tenant.timezone)
    current_period = local_today.replace(day=1)
    period_start_utc, period_end_utc = get_billing_period_utc_bounds(
        tenant.timezone, current_period
    )
    return tenant, local_today, current_period, period_start_utc, period_end_utc


def _load_period_subscriptions(
    db: Session,
    tenant_id: uuid.UUID,
    current_period: date,
    period_start_utc: datetime,
    period_end_utc: datetime,
    customer_ids: list[uuid.UUID] | None = None,
    include_plan_name: bool = False,
):
    paid_subq = paid_by_subscription_subquery(tenant_id, current_period)
    cols = [Subscription]
    if include_plan_name:
        cols.append(Plan.name)
    cols.extend(
        [
            Customer.status.label("cust_status"),
            func.coalesce(paid_subq.c.paid_total, Decimal("0.00")).label("paid_total"),
        ]
    )

    stmt = (
        select(*cols)
        .join(
            Customer,
            and_(
                Customer.tenant_id == Subscription.tenant_id,
                Customer.id == Subscription.customer_id,
            ),
        )
        .outerjoin(paid_subq, paid_subq.c.sub_id == Subscription.id)
        .where(
            Subscription.tenant_id == tenant_id,
            or_(
                and_(
                    Customer.status == "active",
                    Subscription.status.in_(ACTIVE_SUBSCRIPTION_STATUSES),
                ),
                and_(
                    Subscription.status == "cancelled",
                    Subscription.cancelled_at >= period_start_utc,
                    Subscription.cancelled_at < period_end_utc,
                ),
            ),
        )
    )
    if include_plan_name:
        stmt = stmt.join(
            Plan,
            and_(Plan.tenant_id == Subscription.tenant_id, Plan.id == Subscription.plan_id),
        )
    if customer_ids is not None:
        stmt = stmt.where(Subscription.customer_id.in_(customer_ids))

    stmt = stmt.order_by(
        Subscription.cancelled_at.desc().nulls_last(),
        Subscription.created_at.desc(),
        Subscription.id.desc(),
    )
    return db.execute(stmt).all()


def get_dashboard_summary(db: Session, tenant_id: uuid.UUID) -> DashboardSummaryResponse:
    """Compute current billing-period KPI metrics in the tenant's local timezone."""
    tenant, local_today, current_period, period_start_utc, period_end_utc = _get_period_context(
        db, tenant_id
    )

    kpi_counts = db.execute(
        select(
            func.coalesce(
                select(func.count(Customer.id))
                .where(Customer.tenant_id == tenant_id, Customer.status == "active")
                .scalar_subquery(),
                0,
            ).label("active_students_count"),
            func.coalesce(
                select(func.sum(Payment.amount))
                .where(
                    Payment.tenant_id == tenant_id,
                    Payment.billing_period == current_period,
                )
                .scalar_subquery(),
                Decimal("0.00"),
            ).label("collected_this_month"),
        )
    ).one()
    active_students_count = int(kpi_counts.active_students_count)
    collected_this_month = Decimal(kpi_counts.collected_this_month).quantize(Decimal("0.01"))

    rows = _load_period_subscriptions(
        db,
        tenant_id,
        current_period,
        period_start_utc,
        period_end_utc,
        include_plan_name=False,
    )

    total_pending = Decimal("0.00")
    overdue_count = 0
    for sub, _cust_status, paid_raw in rows:
        paid_total = Decimal(paid_raw).quantize(Decimal("0.01"))
        if sub.status in ACTIVE_SUBSCRIPTION_STATUSES:
            pending, fee_status = compute_fee_status(
                agreed_price=sub.agreed_price,
                paid_total=paid_total,
                billing_period=current_period,
                local_today=local_today,
                grace_period_days=tenant.grace_period_days,
            )
            total_pending += pending
            if fee_status == "overdue":
                overdue_count += 1
        elif sub.status == "cancelled" and is_cancelled_in_current_period(
            sub.cancelled_at, tenant.timezone, current_period
        ):
            pending = compute_pending_balance(sub.agreed_price, paid_total)
            if pending > Decimal("0.00"):
                total_pending += pending

    return DashboardSummaryResponse(
        billing_period=current_period,
        active_students_count=active_students_count,
        collected_this_month=collected_this_month,
        total_pending=total_pending.quantize(Decimal("0.01")),
        overdue_count=overdue_count,
    )


def list_dashboard_students(
    db: Session,
    tenant_id: uuid.UUID,
    tab: DashboardTab = "all",
) -> list[DashboardStudentRow]:
    """Return students filtered by dashboard fee tab with current-period payment status."""
    tenant, local_today, current_period, period_start_utc, period_end_utc = _get_period_context(
        db, tenant_id
    )

    target_status = "inactive" if tab == "former" else "active"
    customers = db.scalars(
        select(Customer)
        .where(Customer.tenant_id == tenant_id, Customer.status == target_status)
        .order_by(Customer.full_name.asc(), Customer.id.asc())
    ).all()
    if not customers:
        return []

    customer_ids = [c.id for c in customers]
    sub_rows = _load_period_subscriptions(
        db,
        tenant_id,
        current_period,
        period_start_utc,
        period_end_utc,
        customer_ids=customer_ids,
        include_plan_name=True,
    )

    active_by_customer: dict[uuid.UUID, tuple[Subscription, str, Decimal]] = {}
    unpaid_exits_by_customer: dict[uuid.UUID, list[DashboardExitBalance]] = {}

    for sub, plan_name, _cust_status, paid_raw in sub_rows:
        paid_total = Decimal(paid_raw).quantize(Decimal("0.01"))
        if sub.status in ACTIVE_SUBSCRIPTION_STATUSES:
            active_by_customer.setdefault(sub.customer_id, (sub, plan_name, paid_total))
        elif sub.status == "cancelled" and is_cancelled_in_current_period(
            sub.cancelled_at, tenant.timezone, current_period
        ):
            pending_exit = compute_pending_balance(sub.agreed_price, paid_total)
            if pending_exit > Decimal("0.00"):
                unpaid_exits_by_customer.setdefault(sub.customer_id, []).append(
                    DashboardExitBalance(
                        subscription_id=sub.id,
                        plan_name=plan_name,
                        agreed_price=sub.agreed_price,
                        paid_this_month=paid_total,
                        pending_balance=pending_exit,
                    )
                )

    fallback_customer_ids = [
        c.id for c in customers if c.id not in active_by_customer
    ]
    paid_by_customer: dict[uuid.UUID, Decimal] = {}
    if fallback_customer_ids:
        customer_paid_rows = db.execute(
            select(
                Payment.customer_id,
                func.coalesce(func.sum(Payment.amount), Decimal("0.00")).label("customer_paid"),
            )
            .where(
                Payment.tenant_id == tenant_id,
                Payment.billing_period == current_period,
                Payment.customer_id.in_(fallback_customer_ids),
            )
            .group_by(Payment.customer_id)
        ).all()
        paid_by_customer = {
            cid: Decimal(val).quantize(Decimal("0.01")) for cid, val in customer_paid_rows
        }

    result: list[DashboardStudentRow] = []
    for cust in customers:
        active_entry = active_by_customer.get(cust.id)
        exit_balances = unpaid_exits_by_customer.get(cust.id, [])

        if cust.status == "inactive":
            total_exit_agreed = (
                sum((e.agreed_price for e in exit_balances), Decimal("0.00")).quantize(
                    Decimal("0.01")
                )
                if exit_balances
                else None
            )
            total_exit_pending = (
                sum((e.pending_balance for e in exit_balances), Decimal("0.00")).quantize(
                    Decimal("0.01")
                )
                if exit_balances
                else None
            )
            result.append(
                DashboardStudentRow(
                    customer_id=cust.id,
                    full_name=cust.full_name,
                    phone=cust.phone,
                    subscription_id=None,
                    settleable_subscription_id=(
                        exit_balances[0].subscription_id if exit_balances else None
                    ),
                    plan_name=(exit_balances[0].plan_name if exit_balances else None),
                    agreed_price=total_exit_agreed,
                    paid_this_month=paid_by_customer.get(cust.id, Decimal("0.00")),
                    pending_balance=total_exit_pending,
                    fee_status="former",
                    exit_balances=exit_balances,
                )
            )
            continue

        if active_entry is not None:
            sub, plan_name, sub_paid = active_entry
            pending, fee_status = compute_fee_status(
                agreed_price=sub.agreed_price,
                paid_total=sub_paid,
                billing_period=current_period,
                local_today=local_today,
                grace_period_days=tenant.grace_period_days,
            )
            include = (
                tab == "all"
                or (tab == "paid" and fee_status == "paid")
                or (tab == "partial" and fee_status == "partial")
                or (tab == "unpaid" and fee_status in ("due", "overdue"))
            )
            if not include:
                continue
            result.append(
                DashboardStudentRow(
                    customer_id=cust.id,
                    full_name=cust.full_name,
                    phone=cust.phone,
                    subscription_id=sub.id,
                    settleable_subscription_id=None,
                    plan_name=plan_name,
                    agreed_price=sub.agreed_price,
                    paid_this_month=sub_paid,
                    pending_balance=pending,
                    fee_status=fee_status,
                    exit_balances=exit_balances,
                )
            )
            continue

        if tab != "all":
            continue
        total_exit_agreed = (
            sum((e.agreed_price for e in exit_balances), Decimal("0.00")).quantize(
                Decimal("0.01")
            )
            if exit_balances
            else None
        )
        total_exit_pending = (
            sum((e.pending_balance for e in exit_balances), Decimal("0.00")).quantize(
                Decimal("0.01")
            )
            if exit_balances
            else None
        )
        result.append(
            DashboardStudentRow(
                customer_id=cust.id,
                full_name=cust.full_name,
                phone=cust.phone,
                subscription_id=None,
                settleable_subscription_id=(
                    exit_balances[0].subscription_id if exit_balances else None
                ),
                plan_name=(exit_balances[0].plan_name if exit_balances else None),
                agreed_price=total_exit_agreed,
                paid_this_month=paid_by_customer.get(cust.id, Decimal("0.00")),
                pending_balance=total_exit_pending,
                fee_status="no_plan",
                exit_balances=exit_balances,
            )
        )

    return result
