from datetime import UTC, datetime, timedelta
from decimal import Decimal
import hmac
import re
from typing import Annotated, Any
import uuid

from fastapi import BackgroundTasks, Depends, Header, HTTPException, status
from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import (
    InactiveTenantError,
    get_pg_constraint_name,
    get_session_factory,
    set_tenant_context,
)
from app.core.schemas import parse_money_string
from app.core.security import normalize_phone
from app.modules.auth.models import Tenant
from app.modules.automation.models import AutomationPendingPrompt, ReminderLog
from app.modules.automation.schemas import (
    AutomationCommandRequest,
    AutomationCommandResponse,
    DueReminderItem,
    ReminderMarkSentItem,
    ReminderMarkSentResponse,
)
from app.modules.customers import service as customers_service
from app.modules.customers.models import Customer
from app.modules.customers.schemas import CustomerUpdateRequest
from app.modules.payments import service as payments_service
from app.modules.payments.balance import (
    compute_pending_balance,
    get_billing_period_utc_bounds,
    get_paid_total_for_period,
    get_tenant_local_now,
    get_tenant_or_403,
    is_cancelled_in_current_period,
    paid_by_subscription_subquery,
)
from app.modules.payments.schemas import PaymentCreateRequest
from app.modules.plans.models import Plan
from app.modules.subscriptions import service as subscriptions_service
from app.modules.subscriptions.models import ACTIVE_SUBSCRIPTION_STATUSES, Subscription
from app.modules.subscriptions.schemas import SubscriptionUpdateRequest

_USAGE_HELP = (
    "Unrecognized command. Supported commands:\n"
    "- PAID <phone> <amount>\n"
    "- PRICE <phone> <new_price> [note]\n"
    "- LEFT <phone> [reason]"
)


def verify_automation_secret(
    x_automation_secret: Annotated[str | None, Header(alias="X-Automation-Secret")] = None,
) -> None:
    """Enforce X-Automation-Secret for all /api/v1/automation/* endpoints."""
    settings = get_settings()
    if not settings.AUTOMATION_SECRET:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Automation webhook secret is not configured.",
        )
    if not x_automation_secret or not hmac.compare_digest(
        x_automation_secret, settings.AUTOMATION_SECRET
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid automation secret.",
        )


AutomationSecretDep = Annotated[None, Depends(verify_automation_secret)]


def _find_target_subscription_for_paid(
    db: Session, tenant: Tenant, customer_id: uuid.UUID
) -> tuple[Subscription, str] | None:
    active_row = db.execute(
        select(Subscription, Plan.name)
        .join(Plan, and_(Plan.tenant_id == Subscription.tenant_id, Plan.id == Subscription.plan_id))
        .where(
            Subscription.tenant_id == tenant.id,
            Subscription.customer_id == customer_id,
            Subscription.status.in_(ACTIVE_SUBSCRIPTION_STATUSES),
        )
        .limit(1)
    ).first()
    if active_row is not None:
        return active_row[0], active_row[1]

    local_now = get_tenant_local_now(tenant.timezone)
    current_period = local_now.date().replace(day=1)
    period_start_utc, period_end_utc = get_billing_period_utc_bounds(
        tenant.timezone, current_period
    )
    cancelled_rows = db.execute(
        select(Subscription, Plan.name)
        .join(Plan, and_(Plan.tenant_id == Subscription.tenant_id, Plan.id == Subscription.plan_id))
        .where(
            Subscription.tenant_id == tenant.id,
            Subscription.customer_id == customer_id,
            Subscription.status == "cancelled",
            Subscription.cancelled_at >= period_start_utc,
            Subscription.cancelled_at < period_end_utc,
        )
        .order_by(Subscription.cancelled_at.desc(), Subscription.id.desc())
    ).all()
    for sub, plan_name in cancelled_rows:
        if not is_cancelled_in_current_period(sub.cancelled_at, tenant.timezone, current_period):
            continue
        paid_total = get_paid_total_for_period(db, tenant.id, sub.id, current_period)
        if compute_pending_balance(sub.agreed_price, paid_total) > Decimal("0.00"):
            return sub, plan_name
    return None


def _execute_command_for_customer(
    db: Session,
    tenant: Tenant,
    customer: Customer,
    command_type: str,
    cmd_payload: dict[str, Any],
    whatsapp_message_id: str,
    background_tasks: BackgroundTasks | None,
) -> AutomationCommandResponse:
    if command_type == "PAID":
        target = _find_target_subscription_for_paid(db, tenant, customer.id)
        if target is None:
            return AutomationCommandResponse(
                ok=False,
                status="error",
                command_type="PAID",
                customer_id=customer.id,
                reply_text=f"{customer.full_name} does not have an active plan or unpaid exit balance.",
            )
        sub, plan_name = target
        amount = Decimal(cmd_payload["amount"])
        try:
            result, created = payments_service.record_payment(
                db,
                tenant.id,
                PaymentCreateRequest(
                    subscription_id=sub.id,
                    amount=amount,
                    payment_method="cash",
                    idempotency_key=whatsapp_message_id,
                ),
                source="whatsapp",
                background_tasks=background_tasks,
            )
        except HTTPException as exc:
            return AutomationCommandResponse(
                ok=False,
                status="error",
                command_type="PAID",
                customer_id=customer.id,
                subscription_id=sub.id,
                reply_text=f"Could not record payment for {customer.full_name}: {exc.detail}",
            )

        recipient = customer.guardian_phone or customer.phone
        amt_str = f"{tenant.currency} {result.payment.amount:.2f}"
        pending_str = f"{tenant.currency} {result.pending_balance:.2f}"
        if not created:
            return AutomationCommandResponse(
                ok=True,
                status="idempotent_replay",
                command_type="PAID",
                payment_id=result.payment.id,
                customer_id=customer.id,
                subscription_id=sub.id,
                reply_text=f"Already recorded {amt_str} for {customer.full_name}. Pending balance: {pending_str}.",
                recipient_phone=None,
                receipt_text=None,
            )

        receipt = (
            f"Payment received for {customer.full_name} ({plan_name}): {amt_str}. "
            f"Remaining balance: {pending_str}. Thank you — {tenant.business_name}."
        )
        return AutomationCommandResponse(
            ok=True,
            status="executed",
            command_type="PAID",
            payment_id=result.payment.id,
            customer_id=customer.id,
            subscription_id=sub.id,
            reply_text=f"Recorded {amt_str} for {customer.full_name}. Remaining balance: {pending_str}.",
            recipient_phone=recipient,
            receipt_text=receipt,
        )

    if command_type == "PRICE":
        active_sub = db.scalars(
            select(Subscription).where(
                Subscription.tenant_id == tenant.id,
                Subscription.customer_id == customer.id,
                Subscription.status.in_(ACTIVE_SUBSCRIPTION_STATUSES),
            )
        ).one_or_none()
        if active_sub is None:
            return AutomationCommandResponse(
                ok=False,
                status="error",
                command_type="PRICE",
                customer_id=customer.id,
                reply_text=f"{customer.full_name} has no active subscription to re-price.",
            )
        new_price = Decimal(cmd_payload["new_price"])
        note = cmd_payload.get("note")
        update_req = (
            SubscriptionUpdateRequest(agreed_price=new_price, discount_note=note)
            if note is not None
            else SubscriptionUpdateRequest(agreed_price=new_price)
        )
        try:
            updated = subscriptions_service.update_subscription(
                db,
                tenant.id,
                active_sub.id,
                update_req,
            )
        except HTTPException as exc:
            return AutomationCommandResponse(
                ok=False,
                status="error",
                command_type="PRICE",
                customer_id=customer.id,
                subscription_id=active_sub.id,
                reply_text=f"Could not update fee for {customer.full_name}: {exc.detail}",
            )
        return AutomationCommandResponse(
            ok=True,
            status="executed",
            command_type="PRICE",
            customer_id=customer.id,
            subscription_id=updated.id,
            reply_text=f"Updated {customer.full_name} ({updated.plan_name}) fee to {tenant.currency} {updated.agreed_price:.2f}.",
        )

    # LEFT command
    reason = cmd_payload.get("reason")
    try:
        customers_service.update_customer(
            db,
            tenant.id,
            customer.id,
            CustomerUpdateRequest(status="inactive", cancellation_reason=reason),
        )
    except HTTPException as exc:
        return AutomationCommandResponse(
            ok=False,
            status="error",
            command_type="LEFT",
            customer_id=customer.id,
            reply_text=f"Could not deactivate {customer.full_name}: {exc.detail}",
        )
    return AutomationCommandResponse(
        ok=True,
        status="executed",
        command_type="LEFT",
        customer_id=customer.id,
        reply_text=f"Marked {customer.full_name} as inactive and cancelled any active subscription.",
    )


def _resolve_open_prompts(
    db: Session, tenant_id: uuid.UUID, owner_phone: str, now_utc: datetime
) -> None:
    open_prompts = db.scalars(
        select(AutomationPendingPrompt)
        .where(
            AutomationPendingPrompt.tenant_id == tenant_id,
            AutomationPendingPrompt.owner_phone == owner_phone,
            AutomationPendingPrompt.resolved_at.is_(None),
        )
        .with_for_update()
    ).all()
    for p in open_prompts:
        p.resolved_at = now_utc
    if open_prompts:
        db.flush()


def parse_and_execute_command(
    db: Session,
    payload: AutomationCommandRequest,
    background_tasks: BackgroundTasks | None = None,
) -> AutomationCommandResponse:
    """Resolve tenant by owner WhatsApp, parse command or sibling choice, and execute."""
    tenant_id = db.execute(
        text("SELECT automation_get_tenant_by_whatsapp(:phone)"),
        {"phone": payload.owner_whatsapp_number},
    ).scalar_one_or_none()
    if tenant_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Owner WhatsApp number is not linked to an active workspace.",
        )

    try:
        set_tenant_context(db, tenant_id)
    except InactiveTenantError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This workspace is inactive.",
        ) from exc

    tenant = get_tenant_or_403(db, tenant_id)
    text_body = payload.message_text.strip()
    now_utc = datetime.now(UTC)

    # Numeric disambiguation reply (strict ASCII digits e.g. "1", "2")
    if re.fullmatch(r"[0-9]+", text_body):
        choice = int(text_body)
        prompt = db.scalars(
            select(AutomationPendingPrompt)
            .where(
                AutomationPendingPrompt.tenant_id == tenant.id,
                AutomationPendingPrompt.owner_phone == payload.owner_whatsapp_number,
                AutomationPendingPrompt.resolved_at.is_(None),
            )
            .order_by(
                AutomationPendingPrompt.created_at.desc(),
                AutomationPendingPrompt.id.desc(),
            )
            .limit(1)
            .with_for_update()
        ).one_or_none()
        if prompt is None:
            return AutomationCommandResponse(
                ok=False,
                status="not_found",
                command_type="CHOICE",
                reply_text="No pending selection found. Please send a command first.",
            )
        if prompt.expires_at <= now_utc:
            prompt.resolved_at = now_utc
            db.flush()
            return AutomationCommandResponse(
                ok=False,
                status="invalid_command",
                command_type="CHOICE",
                reply_text="Previous selection expired after 5 minutes. Please resend your command.",
            )
        candidates = prompt.candidates_json
        if choice < 1 or choice > len(candidates):
            return AutomationCommandResponse(
                ok=False,
                status="invalid_command",
                command_type="CHOICE",
                reply_text=f"Please reply with a number between 1 and {len(candidates)}.",
            )

        selected = candidates[choice - 1]
        prompt.resolved_at = now_utc
        db.flush()

        cust_stmt = select(Customer).where(
            Customer.tenant_id == tenant.id,
            Customer.id == uuid.UUID(selected["customer_id"]),
        )
        if prompt.command_type != "PAID":
            cust_stmt = cust_stmt.where(Customer.status == "active")
        customer = db.scalars(cust_stmt).one_or_none()
        if customer is None:
            return AutomationCommandResponse(
                ok=False,
                status="not_found",
                command_type="CHOICE",
                reply_text=f"Selected student ({selected['full_name']}) is no longer eligible.",
            )
        return _execute_command_for_customer(
            db=db,
            tenant=tenant,
            customer=customer,
            command_type=prompt.command_type,
            cmd_payload=prompt.payload_json,
            whatsapp_message_id=payload.whatsapp_message_id,
            background_tasks=background_tasks,
        )

    # New non-numeric command locks & invalidates any open prompts from this owner
    _resolve_open_prompts(db, tenant.id, payload.owner_whatsapp_number, now_utc)

    head = text_body.split(maxsplit=1)[0].upper()
    if head == "PAID":
        parts = text_body.split()
        if len(parts) != 3:
            return AutomationCommandResponse(
                ok=False,
                status="invalid_command",
                command_type="PAID",
                reply_text="Usage: PAID <phone> <amount>",
            )
        try:
            target_phone = normalize_phone(parts[1])
            amount = parse_money_string(parts[2], allow_zero=False)
        except ValueError as exc:
            return AutomationCommandResponse(
                ok=False,
                status="invalid_command",
                command_type="PAID",
                reply_text=f"Invalid PAID command: {exc}",
            )
        cmd_payload: dict[str, Any] = {"amount": f"{amount:.2f}"}
    elif head == "PRICE":
        parts = text_body.split(maxsplit=3)
        if len(parts) < 3:
            return AutomationCommandResponse(
                ok=False,
                status="invalid_command",
                command_type="PRICE",
                reply_text="Usage: PRICE <phone> <new_price> [note]",
            )
        try:
            target_phone = normalize_phone(parts[1])
            new_price = parse_money_string(parts[2], allow_zero=True)
        except ValueError as exc:
            return AutomationCommandResponse(
                ok=False,
                status="invalid_command",
                command_type="PRICE",
                reply_text=f"Invalid PRICE command: {exc}",
            )
        note = (parts[3].strip() or None) if len(parts) == 4 else None
        if note is not None and len(note) > 500:
            return AutomationCommandResponse(
                ok=False,
                status="invalid_command",
                command_type="PRICE",
                reply_text="Discount note cannot exceed 500 characters.",
            )
        cmd_payload = {"new_price": f"{new_price:.2f}", "note": note}
    elif head == "LEFT":
        parts = text_body.split(maxsplit=2)
        if len(parts) < 2:
            return AutomationCommandResponse(
                ok=False,
                status="invalid_command",
                command_type="LEFT",
                reply_text="Usage: LEFT <phone> [reason]",
            )
        try:
            target_phone = normalize_phone(parts[1])
        except ValueError as exc:
            return AutomationCommandResponse(
                ok=False,
                status="invalid_command",
                command_type="LEFT",
                reply_text=f"Invalid LEFT command: {exc}",
            )
        reason = (parts[2].strip() or None) if len(parts) == 3 else None
        if reason is not None and len(reason) > 500:
            return AutomationCommandResponse(
                ok=False,
                status="invalid_command",
                command_type="LEFT",
                reply_text="Cancellation reason cannot exceed 500 characters.",
            )
        cmd_payload = {"reason": reason}
    else:
        return AutomationCommandResponse(
            ok=False,
            status="invalid_command",
            reply_text=_USAGE_HELP,
        )

    all_phone_matches = db.scalars(
        select(Customer)
        .where(
            Customer.tenant_id == tenant.id,
            or_(Customer.phone == target_phone, Customer.guardian_phone == target_phone),
        )
        .order_by(Customer.full_name.asc(), Customer.id.asc())
    ).all()

    if head == "PAID":
        matches = [
            c
            for c in all_phone_matches
            if c.status == "active" or _find_target_subscription_for_paid(db, tenant, c.id) is not None
        ]
    else:
        matches = [c for c in all_phone_matches if c.status == "active"]

    if not matches:
        return AutomationCommandResponse(
            ok=False,
            status="not_found",
            command_type=head,  # type: ignore[arg-type]
            reply_text=f"No eligible student found matching {target_phone}.",
        )

    if len(matches) == 1:
        return _execute_command_for_customer(
            db=db,
            tenant=tenant,
            customer=matches[0],
            command_type=head,
            cmd_payload=cmd_payload,
            whatsapp_message_id=payload.whatsapp_message_id,
            background_tasks=background_tasks,
        )

    candidates = [
        {
            "index": idx + 1,
            "customer_id": str(cust.id),
            "full_name": cust.full_name,
            "phone": cust.phone,
        }
        for idx, cust in enumerate(matches)
    ]
    prompt = AutomationPendingPrompt(
        tenant_id=tenant.id,
        owner_phone=payload.owner_whatsapp_number,
        command_type=head,
        payload_json=cmd_payload,
        candidates_json=candidates,
        expires_at=now_utc + timedelta(minutes=5),
    )
    db.add(prompt)
    db.flush()

    lines = [
        f"Multiple students found for {target_phone}. Reply with a number (expires in 5 min):"
    ]
    for item in candidates:
        lines.append(f"{item['index']}. {item['full_name']} ({item['phone']})")

    return AutomationCommandResponse(
        ok=True,
        status="disambiguation_required",
        command_type=head,  # type: ignore[arg-type]
        pending_prompt_id=prompt.id,
        reply_text="\n".join(lines),
    )


def list_due_reminders() -> list[DueReminderItem]:
    """Enumerate active tenants at local window 10..12 past grace period and return unnotified debtors."""
    session_factory = get_session_factory()
    with session_factory() as lookup_db:
        tenant_rows = lookup_db.execute(
            text(
                "SELECT id, business_name, currency, timezone, grace_period_days "
                "FROM automation_list_active_tenants()"
            )
        ).mappings().all()

    due_items: list[DueReminderItem] = []

    for t_row in tenant_rows:
        t_id: uuid.UUID = t_row["id"]
        tz: str = t_row["timezone"]
        grace_days: int = t_row["grace_period_days"]
        local_now = get_tenant_local_now(tz)
        if local_now.hour < 10 or local_now.hour > 12 or local_now.day <= grace_days:
            continue

        local_today = local_now.date()
        current_period = local_today.replace(day=1)
        period_start_utc, period_end_utc = get_billing_period_utc_bounds(tz, current_period)

        with session_factory() as tdb:
            try:
                set_tenant_context(tdb, t_id)
                paid_subq = paid_by_subscription_subquery(t_id, current_period)
                already_logged = (
                    select(ReminderLog.id)
                    .where(
                        ReminderLog.tenant_id == t_id,
                        ReminderLog.customer_id == Customer.id,
                        ReminderLog.billing_period == current_period,
                        ReminderLog.sent_date == local_today,
                    )
                    .exists()
                )
                rows = tdb.execute(
                    select(
                        Customer,
                        Subscription,
                        Plan.name,
                        func.coalesce(paid_subq.c.paid_total, Decimal("0.00")).label("paid_total"),
                    )
                    .join(
                        Subscription,
                        and_(
                            Subscription.tenant_id == Customer.tenant_id,
                            Subscription.customer_id == Customer.id,
                        ),
                    )
                    .join(
                        Plan,
                        and_(
                            Plan.tenant_id == Subscription.tenant_id,
                            Plan.id == Subscription.plan_id,
                        ),
                    )
                    .outerjoin(paid_subq, paid_subq.c.sub_id == Subscription.id)
                    .where(
                        Customer.tenant_id == t_id,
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
                        ~already_logged,
                    )
                    .order_by(
                        Customer.full_name.asc(),
                        Customer.id.asc(),
                        Subscription.cancelled_at.asc().nulls_first(),
                        Subscription.id.desc(),
                    )
                ).all()
            except InactiveTenantError:
                continue

            currency: str = t_row["currency"]
            business_name: str = t_row["business_name"]

            per_customer: dict[uuid.UUID, tuple[Customer, str, Decimal, Decimal, Decimal]] = {}
            for cust, sub, plan_name, paid_raw in rows:
                if sub.status == "cancelled" and not is_cancelled_in_current_period(
                    sub.cancelled_at, tz, current_period
                ):
                    continue
                paid_total = Decimal(paid_raw).quantize(Decimal("0.01"))
                pending = compute_pending_balance(sub.agreed_price, paid_total)
                if pending <= Decimal("0.00"):
                    continue
                if cust.id not in per_customer:
                    per_customer[cust.id] = (
                        cust,
                        plan_name,
                        sub.agreed_price,
                        paid_total,
                        pending,
                    )
                else:
                    existing_cust, first_plan, agg_agreed, agg_paid, agg_pending = per_customer[
                        cust.id
                    ]
                    per_customer[cust.id] = (
                        existing_cust,
                        first_plan,
                        agg_agreed + sub.agreed_price,
                        agg_paid + paid_total,
                        agg_pending + pending,
                    )

            for cust, plan_name, agreed_sum, paid_sum, pending_sum in per_customer.values():
                recipient_phone = cust.guardian_phone or cust.phone
                msg = (
                    f"Reminder from {business_name}: Fee due for {cust.full_name} "
                    f"({plan_name}) for {current_period.strftime('%B %Y')}: "
                    f"{currency} {pending_sum:.2f} pending. Thank you."
                )
                due_items.append(
                    DueReminderItem(
                        tenant_id=t_id,
                        business_name=business_name,
                        customer_id=cust.id,
                        student_name=cust.full_name,
                        recipient_phone=recipient_phone,
                        currency=currency,
                        plan_name=plan_name,
                        billing_period=current_period,
                        sent_date=local_today,
                        agreed_price=agreed_sum,
                        paid_this_month=paid_sum,
                        pending_balance=pending_sum,
                        message_text=msg,
                    )
                )

    return due_items


def mark_reminders_sent(items: list[ReminderMarkSentItem]) -> ReminderMarkSentResponse:
    """Idempotently record sent reminders in reminder_logs per tenant RLS context."""
    if not items:
        return ReminderMarkSentResponse(inserted_count=0, skipped_duplicates=0)

    by_tenant: dict[uuid.UUID, list[ReminderMarkSentItem]] = {}
    for item in items:
        by_tenant.setdefault(item.tenant_id, []).append(item)

    session_factory = get_session_factory()

    # Pre-validate active tenants and customer ownership before committing across multiple tenants.
    for t_id, tenant_items in by_tenant.items():
        cust_ids = {entry.customer_id for entry in tenant_items}
        with session_factory() as check_db:
            try:
                set_tenant_context(check_db, t_id)
                found_ids = set(
                    check_db.scalars(
                        select(Customer.id).where(
                            Customer.tenant_id == t_id,
                            Customer.id.in_(cust_ids),
                        )
                    ).all()
                )
            except InactiveTenantError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Target workspace not found or inactive.",
                ) from exc
            if found_ids != cust_ids:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Customer not found in target workspace.",
                )

    inserted = 0
    skipped = 0
    for t_id, tenant_items in by_tenant.items():
        with session_factory() as tdb:
            try:
                set_tenant_context(tdb, t_id)
                for entry in tenant_items:
                    stmt = (
                        pg_insert(ReminderLog)
                        .values(
                            tenant_id=entry.tenant_id,
                            customer_id=entry.customer_id,
                            billing_period=entry.billing_period,
                            sent_date=entry.sent_date,
                        )
                        .on_conflict_do_nothing(
                            constraint="uq_reminder_logs_tenant_cust_period_date"
                        )
                        .returning(ReminderLog.id)
                    )
                    try:
                        with tdb.begin_nested():
                            inserted_id = tdb.execute(stmt).scalar_one_or_none()
                    except IntegrityError as exc:
                        _sqlstate, constraint = get_pg_constraint_name(exc)
                        if constraint == "fk_reminder_logs_tenant_customer":
                            raise HTTPException(
                                status_code=status.HTTP_404_NOT_FOUND,
                                detail="Customer not found in target workspace.",
                            ) from exc
                        raise
                    if inserted_id is not None:
                        inserted += 1
                    else:
                        skipped += 1
                tdb.commit()
            except InactiveTenantError as exc:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="Target workspace not found or inactive.",
                ) from exc

    return ReminderMarkSentResponse(inserted_count=inserted, skipped_duplicates=skipped)
