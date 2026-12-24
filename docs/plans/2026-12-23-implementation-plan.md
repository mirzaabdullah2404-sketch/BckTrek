# Implementation Plan — Membership & Subscription Management Platform (v1.0)

**Problem Statement:** Small coaching centers (~50–60 students) currently track monthly fees, sibling discounts, and partial cash installments manually, leading to forgotten follow-ups, lost installment history, and slow WhatsApp updates. This platform replaces ad-hoc spreadsheets with an auditable multi-tenant ledger and automated WhatsApp commands/reminders.

**Goal:** Build a bug-resistant, multi-tenant Modular Monolith (FastAPI + PostgreSQL with RLS + React/Tailwind + n8n) for managing ~50–60 coaching center students, custom pricing, partial cash payments, and WhatsApp automation.

**Core Strategy to Minimize Bugs:**
1. **Strict Build Order (M0 → M7):** Never start the next module until the current module's automated tests pass.
2. **One Source of Truth:** All business rules live in `service.py` files. Both the React UI (via REST) and n8n (via webhook routes) call the exact same service functions.
3. **Database Enforces Rules:** Use PostgreSQL constraints (`CHECK`, composite tenant-scoped `FOREIGN KEY`, partial `UNIQUE` indexes) and `FORCE ROW LEVEL SECURITY` so bad data cannot enter the database even if a route has a bug.
4. **No Ambiguous Data Types:** Use `NUMERIC(12, 2)` for money (serialized as fixed-2-decimal strings in JSON), `DATE` (`YYYY-MM-01`) for billing months, and `TIMESTAMPTZ` (UTC) for timestamps.

---

## Alternatives Considered

| Choice Made | Rejected Alternative | Why We Rejected It |
| :--- | :--- | :--- |
| PostgreSQL `FORCE ROW LEVEL SECURITY` + `app_user` (`NOBYPASSRLS`) + composite tenant FKs | App-level `WHERE tenant_id = ...` filters only | A single forgotten filter or cross-tenant FK leaks data across tenants; DB-enforced RLS + composite FKs block cross-tenant reads, writes, and links. |
| Shared schema with `tenant_id` RLS | Separate PostgreSQL schema per tenant | Schema-per-tenant multiplies Alembic migration runs and connection pool overhead for a ~50–60 student SaaS. |
| Narrow `SECURITY DEFINER` SQL functions for pre-auth & M7 tenant lookup | Giving `app_user` `BYPASSRLS` or disabling RLS on `users`/`tenants` | `BYPASSRLS` disables protection everywhere; narrow `SECURITY DEFINER` functions revoked from `PUBLIC`/`anon`/`authenticated` keep RLS intact. |
| Synchronous SQLAlchemy 2.0 + `psycopg[binary]` | Async SQLAlchemy + `asyncpg` | FastAPI runs sync routes in a threadpool, Alembic runs natively without async loop wrappers, and 50–60 students per tenant does not require async DB I/O. |
| Stateless `HS256` JWT (24h TTL) in `localStorage` | Server-side session table or refresh-token rotation in v1.0 | Single-owner-per-workspace v1.0 needs minimal auth complexity; `GET /api/v1/auth/me` verifies user/tenant existence on page load. |
| External `n8n` workflows calling FastAPI webhooks | In-process Python APScheduler + direct Meta/Sheets SDKs | `n8n` provides visual workflow debugging, retries, and built-in WhatsApp + Google Sheets connectors without coupling third-party SDKs into the API. |

---

## Risks & Mitigations

- **Cross-tenant FK linking bypassing RLS:** PostgreSQL FK checks run as table owner and bypass RLS. *Mitigation:* `0003_composite_fks_constraints` enforces composite FKs `(tenant_id, customer_id)`, `(tenant_id, plan_id)`, and `(tenant_id, subscription_id)`.
- **M7 cross-tenant routing / hijacking via `owner_whatsapp_number`:** *Mitigation:* Partial unique index `uq_tenants_owner_whatsapp_number` prevents two tenants from registering the same WhatsApp number (`409 Conflict`).
- **Connection pool prepared-statement errors behind PgBouncer transaction pooling:** *Mitigation:* `DB_PREPARE_THRESHOLD` is configurable in `config.py` (set `None` when using transaction-mode poolers; `5` works on Supabase Session Pooler port `5432`).
- **Threadpool / brute-force exposure on `bcrypt` `/auth/login`:** *Mitigation:* Add reverse-proxy or middleware rate limiting on `/api/v1/auth/login` and `/api/v1/auth/register` before production rollout.
- **Global Lock Hierarchy (`M3–M7`):** Always acquire row locks in strict order **`Tenant -> Plan -> Customer -> Subscription -> Payment`** to prevent PostgreSQL deadlocks. (M5 `create_payment` locks `Customer` `FOR SHARE` before `Subscription` `FOR UPDATE` so `INSERT INTO payments` FK checks never deadlock against `update_customer`.)
- **Unpaid prior months & mid-month proration:** v1.0 bills strictly on the current calendar month (`YYYY-MM-01`) with no mid-month proration; any student enrolled after `grace_period_days` is treated as `overdue` for the current cycle immediately unless paid.
- **M5 -> M7 `BackgroundTask` Session Safety:** Construct plain Python dicts inside the active DB transaction before passing payloads to FastAPI `BackgroundTask`, and send `X-Automation-Secret` when posting to `SHEETS_SYNC_WEBHOOK_URL`.
- **M7 Cross-Tenant Batch Isolation:** M7 reminder jobs create a fresh `session_factory()` session per tenant rather than reusing one session across tenants.

## Non-Goals (Out of Scope for v1.0)

- Attendance or daily usage tracking
- Multi-branch management or staff/receptionist sub-roles (single `owner` per tenant)
- Online payment gateways, automated bank reconciliation, or mobile apps
- Automatic mid-month fee proration or multi-month carry-forward invoicing

---

## Locked Technical Decisions (Zero Ambiguity)

| Decision Area | Exact Rule | Bug This Prevents |
| :--- | :--- | :--- |
| **SQLAlchemy Mode** | Synchronous SQLAlchemy 2.0 (`sqlalchemy>=2.0`) + `psycopg[binary]`. Services call `db.flush()`, never `db.commit()` inside `get_tenant_db()`. | Async event-loop mismatches in Alembic and premature transaction commits clearing transaction-local RLS. |
| **Money & JSON** | `NUMERIC(12, 2)` in PostgreSQL, `Decimal` in Python, fixed-2-decimal strings (e.g. `"5000.00"`) in JSON responses; formatted in React using `workspace.currency`. | Floating-point rounding errors (`4999.999999`) and JS number parsing drift. |
| **Phone Numbers** | Shared `normalize_phone()` (`app/core/security.py`): strip non-digits, strip leading `00`, convert 11-digit local PK mobile `03XXXXXXXXX` → `923XXXXXXXXX`, require 7–15 digits (`ValueError` → `422`). Non-PK numbers must include country code. | `0300...` failing to match `+92300...`, or corrupting non-PK numbers like UK `07...`. |
| **Sibling Phones** | **Do NOT** put a `UNIQUE` constraint on `customers(tenant_id, phone)`. Use non-unique indexes on `(tenant_id, phone)` and `(tenant_id, guardian_phone)`. | Blocking a parent from enrolling two children with the same contact number. |
| **Subscriptions per Student** | At most **1** `active` subscription per student (`UNIQUE (tenant_id, customer_id) WHERE status IN ('active', 'past_due')`, with v1.0 using `'active' | 'cancelled'`). | Ambiguity when owner texts `PAID <phone> <amount>` for one student. |
| **Billing Period** | Calendar month `DATE` always set to the 1st of the month (`YYYY-MM-01`) in `tenants.timezone`. | String-sorting bugs and off-by-one-day midnight timezone bugs. |
| **Grace Period Bounds** | `grace_period_days BETWEEN 0 AND 28` (default `5`). Days `1..grace_period_days` are `due`; day `> grace_period_days` is `overdue`. | Invalid `>28` values breaking February or negative values. |
| **Overpayments** | Reject `amount <= 0` or `amount > pending_balance` with HTTP `400`. | Negative pending balances on the dashboard. |
| **Password Hashing** | `bcrypt` directly (`min_length=8`, max 72 UTF-8 bytes). Do not use `passlib`. | `passlib` crashes on Python 3.12+ / `bcrypt 4.x+`. |
| **Concurrency & Idempotency** | `SELECT ... FROM subscriptions WHERE id = :id FOR UPDATE` before balance math, plus `UNIQUE (tenant_id, idempotency_key)` inside a `begin_nested()` savepoint (`409` if payload differs, `200` if identical). | Double-clicks or n8n webhook retries logging duplicate cash payments. |

---

## Pre-Flight Setup

- **Repository Layout:**
  - `backend/`: `app/core/{config.py,database.py,security.py,models.py}`, `app/main.py`, `app/modules/{auth,plans,customers,subscriptions,payments,dashboard,automation}/`, `alembic/`, `scripts/setup_db_roles.sql`, `tests/`.
  - `frontend/`: `package.json`, `vite.config.ts`, `tsconfig.json`, `src/lib/{api.ts,auth.tsx}`, `src/modules/{auth,plans,customers,subscriptions,payments,dashboard}/`, `src/App.tsx`, `src/main.tsx`.
  - `n8n/`: `inbound_commands.json`, `daily_reminders.json`, `sheets_sync.json`.
- **PostgreSQL Roles (`setup_db_roles.sql`):**
  - Migrations run as an admin role with `BYPASSRLS` (or `SUPERUSER`, e.g., Supabase's `postgres`).
  - FastAPI runtime connects as `app_user` (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS`) with `SELECT, INSERT, UPDATE` on operational tables and `SELECT, INSERT` only on `payments`.

---

## Module-by-Module Implementation Plan

### M0 — Foundation, Schema & Multi-Tenant RLS (Implemented & Hardened)

**Files:** `backend/app/core/{config.py,database.py,security.py,models.py}`, `backend/app/main.py`, `backend/app/modules/*/models.py`, `backend/alembic/versions/{0001_initial_schema.py,0002_rls_and_index_hardening.py,0003_composite_fks_constraints.py}`, `backend/scripts/setup_db_roles.sql`, `backend/tests/{conftest.py,test_security_and_models.py,test_rls_isolation.py}`.

**Tables & Constraints:**
1. `tenants`: `id`, `business_name`, `currency ('PKR')`, `timezone ('Asia/Karachi')`, `owner_whatsapp_number` (partial unique `uq_tenants_owner_whatsapp_number`), `grace_period_days (5, CHECK 0..28)`, `is_active (true)`, `created_at`.
2. `users`: `id`, `tenant_id FK`, `email UNIQUE`, `password_hash`, `role (CHECK role IN ('owner'))`, `created_at`.
3. `plans`: `id`, `tenant_id FK`, `UNIQUE (tenant_id, id)`, `name`, `default_price (>= 0)`, `billing_cycle_days (30, > 0)`, `is_active (true)`, `created_at`.
4. `customers`: `id`, `tenant_id FK`, `UNIQUE (tenant_id, id)`, `full_name`, `phone`, `guardian_name`, `guardian_phone`, `status (CHECK IN ('active', 'inactive'))`, `notes`, `created_at`. Non-unique indexes on `(tenant_id, phone)` and `(tenant_id, guardian_phone)`.
5. `subscriptions`: `id`, `tenant_id FK`, `UNIQUE (tenant_id, id)`, composite FKs `(tenant_id, customer_id)` and `(tenant_id, plan_id)`, `agreed_price (>= 0)`, `discount_note`, `billing_anchor_day (1)`, `status (CHECK IN ('active', 'past_due', 'expired', 'cancelled'))` (v1.0 only writes `'active'` and `'cancelled'`), `started_at`, `cancelled_at`, `cancellation_reason`, `created_at`, partial unique `(tenant_id, customer_id) WHERE status IN ('active', 'past_due')`.
6. `payments`: `id`, `tenant_id FK`, composite FKs `(tenant_id, subscription_id)` and `(tenant_id, customer_id)`, `amount (> 0)`, `billing_period (DATE, EXTRACT(DAY) = 1)`, `payment_method ('cash' | 'bank_transfer' | 'other')`, `source ('web' | 'whatsapp')`, `note`, `idempotency_key` (partial unique per tenant), `paid_at`, `created_at`.

**RLS & Session Wiring:**
- `ENABLE` + `FORCE ROW LEVEL SECURITY` on all 6 tables using `(SELECT NULLIF(current_setting('app.current_tenant_id', true), '')::uuid)`.
- `payments` uses `FOR SELECT`, `FOR INSERT`, and `USING (false)` for `UPDATE`/`DELETE`.
- `get_tenant_db()` sets `db.info["tenant_id"]` and applies `set_config(..., true)` lazily via `after_begin` when a DB transaction actually opens (so `422` validation errors open zero DB connections).
- `auth_register_tenant_owner` and `auth_get_user_by_email` (`SECURITY DEFINER`, `SET search_path = public, pg_temp`) are revoked from `PUBLIC`/`anon`/`authenticated` and granted only to `app_user`.

---

### M1 — Auth & Workspace Settings (Implemented & Hardened)

**Backend (`backend/app/modules/auth/{models,schemas,service,router}.py`):**
- `POST /api/v1/auth/register` (`201`) — Validates email, `available_timezones()`, `<=72` UTF-8 password bytes, normalized WhatsApp phone; returns `409` on duplicate email or duplicate WhatsApp number.
- `POST /api/v1/auth/login` (`200`) — Verifies password; returns generic `401` on bad email/password.
- `GET /api/v1/auth/me` (`200`) — Protected (`CurrentUserDep` + `TenantDbDep`); returns `{ user, workspace }`.
- `GET /api/v1/workspace` & `PATCH /api/v1/workspace` (`200`) — Protected; rejects inactive tenants (`403`), rejects explicit `null` on non-nullable fields (`422`), validates `grace_period_days` (`0..28`) and `available_timezones()`, returns `409` on duplicate `owner_whatsapp_number`.

**Frontend (`frontend/src/lib/{api,auth}.{ts,tsx}`, `frontend/src/modules/auth/{LoginPage,RegisterPage,WorkspaceSettingsPage}.tsx`, `frontend/src/App.tsx`):**
- Fetch wrapper with Bearer auth, stale-token `401` guard, FastAPI/Pydantic error parsing, and logout callback.
- `AuthProvider` rehydrates `{ user, workspace }` via `/api/v1/auth/me` on reload (skipping redundant `/me` right after login/register), syncs token/clear across tabs via `storage` events, and shows a retry screen (without logging out) on transient network/5xx errors.

---

### M2 — Plans (Owner-Defined) (Implemented & Hardened)

**Database Constraints (`0004_plans_constraints.py`):**
- `ck_plans_billing_cycle_monthly` (`billing_cycle_days = 30`), `ck_plans_name_length` (`char_length(btrim(name)) BETWEEN 1 AND 120`), and `uq_plans_tenant_active_name` (`UNIQUE (tenant_id, lower(name)) WHERE is_active = true`).

**Backend (`backend/app/modules/plans/{models,schemas,service,router}.py`, protected by `CurrentUserDep` + `TenantDbDep`):**
- `GET /api/v1/plans?include_archived=false` — Dual-layer `Plan.tenant_id == tenant_id` filter + RLS; returns `is_active = true` by default (capped at `200`).
- `POST /api/v1/plans` (`201`) — Creates plan (`name`, `default_price` `0..9999999999.99`, `billing_cycle_days: Literal[30]`); returns `409` on duplicate active plan name.
- `PATCH /api/v1/plans/{id}` (`200`) — Locks row with `.with_for_update()` scoped to `tenant_id`; updates `name`, `default_price`, or `is_active` (`404` if missing, `409` on duplicate active name). Editing `default_price` never changes existing rows in `subscriptions`. No `DELETE` endpoint.

**Frontend (`frontend/src/modules/plans/PlansPage.tsx`):**
- Active/Archived filter with abort/sequence guard, create/edit modal with decimal precision/range validation, and concurrent-safe `togglingIds` Archive/Restore actions.

**Tests (`backend/tests/test_plans.py`):** Auth/405 checks, overflow/null/non-30 validation (`422`), zero-price plan (`0.00`), duplicate active name (`409`), archive/restore, missing UUID `404`, cross-tenant RLS `404`, and `subscriptions.agreed_price` isolation.

---

### M3 — Customers / Students (Implemented & Hardened)

**Database Constraints (`0005_customers_and_payment_fk.py`):**
- `ck_customers_full_name_length`, `ck_customers_phone_digits`, `ck_customers_guardian_phone_digits`, and 3-column composite FK `fk_payments_tenant_subscription` `(tenant_id, subscription_id, customer_id)` on `payments`.

**Backend (`backend/app/modules/customers/{models,schemas,service,router}.py`, protected by `CurrentUserDep` + `TenantDbDep`):**
- `GET /api/v1/customers?status=active&q=...` — Filter by `status` (`active` | `inactive` | `all`), capped at `500` rows ordered by `(created_at DESC, id DESC)`; search `full_name`/`guardian_name` (`ILIKE`), and when extracted digits in `q` (stripping leading `00`) have length `>= 3`, match `phone`/`guardian_phone` against `%digits%` (and `%92<digits[1:]>%` when `digits` starts with `03`) without calling `normalize_phone()` directly on partial queries.
- `GET /api/v1/customers/{id}` (`200`) — Single `LEFT OUTER JOIN` returning customer plus active subscription summary (`{ id, plan_id, plan_name, agreed_price, discount_note, status }` or `null`).
- `POST /api/v1/customers` (`201`) — Normalizes `phone` and optional `guardian_phone` (non-unique so siblings can share phones).
- `PATCH /api/v1/customers/{id}` (`200`) — Edits fields or toggles `status`; rejects `cancellation_reason` if `status != 'inactive'` (`422`):
  - **Deactivation Rule:** When changing `active -> inactive`, cancel any `active` subscription in the same DB transaction (`status = 'cancelled'`, `cancelled_at = now()`, `cancellation_reason = reason or 'Student marked inactive'`). Keep the module graph acyclic (`subscriptions` may import `Customer` model, never `customers` -> `subscriptions/service.py`).
  - **Reactivation Rule:** Changing `inactive -> active` keeps old subscriptions `cancelled`; the owner assigns a new subscription in M4.

**Frontend (`frontend/src/modules/customers/{types.ts,CustomersPage.tsx,CustomerDetailPage.tsx}`):**
- `Active` / `Former / Inactive` tabs, 300ms debounced search (flushed synchronously on tab switch), Add/Edit modal, "Mark as Left" confirmation modal (fetches active subscription warning first with abort/sequence guard), and student detail view.

**Tests (`backend/tests/test_customers.py`):** Sibling shared phone succeeds, guardian/3+ digit/`0092` search vs `<3` digit and wildcard safety, deactivate (with and without active subscription) + reactivate roundtrip, same-tenant & cross-tenant RLS `404`.

---

### M4 — Subscriptions & Custom Pricing (Implemented & Hardened)

**Backend (`backend/app/modules/{payments/balance.py, subscriptions/{models,schemas,service,router}.py}`, protected by `CurrentUserDep` + `TenantDbDep`):**
- Shared primitive helper [balance.py](file:///d:/BckTrek/backend/app/modules/payments/balance.py) provides `get_tenant_local_today`, `get_current_billing_period`, `is_cancelled_in_current_period`, `get_paid_total_for_period`, and `compute_fee_status` so M4 works standalone with zero circular dependencies.
- `GET /api/v1/subscriptions?customer_id=...` — List subscriptions (most recent first, capped at `200`).
- `POST /api/v1/subscriptions` (`201`) — Locks `Plan` (`FOR SHARE`) then `Customer` (`FOR UPDATE`), validates `customer.status == 'active'` and `plan.is_active == true` (`400` otherwise), copies `plan.default_price` if `agreed_price` is omitted, and uses a `begin_nested()` savepoint to return `409` if an active subscription already exists. No mid-month proration in v1.0.
- `PATCH /api/v1/subscriptions/{id}` (`200`) — Locks `Subscription`, rejects non-active statuses (`409`), updates `agreed_price` or `discount_note` (`400` if `agreed_price < paid_this_month`).
- `GET /api/v1/subscriptions/{id}/exit-summary` (`200`) — Returns `{ subscription_id, billing_period, agreed_price, paid_this_month, pending_balance, fee_status }`, or `409` if cancelled in a prior billing period.
- `POST /api/v1/subscriptions/{id}/cancel` (`200`) — Rejects non-active statuses (`409`); sets `status = 'cancelled'`, `cancelled_at = now()`, `cancellation_reason`.

**Frontend (`frontend/src/modules/subscriptions/{types.ts,AssignPlanModal.tsx,CancelSubscriptionModal.tsx}` integrated into `CustomerDetailPage.tsx` & `CustomersPage.tsx`):**
- Assign Plan & Edit Pricing modal (pre-fills `agreed_price`, editable with `discount_note`), Cancel Subscription modal (shows `/exit-summary`), Subscription History table with dates, and "Mark as Left" exit-balance preview.

**Tests (`backend/tests/test_subscriptions.py`):** Fee-status & UTC-to-tenant-timezone boundary unit tests, custom pricing isolation, `409` on second active subscription, `400` on archived plan/inactive customer or price `< paid_this_month`, and cross-tenant RLS `404`.

---

### M5 — Payments Ledger (Partial Cash)

**Shared Helpers (`backend/app/modules/payments/{balance,schemas,service}.py`, `backend/app/core/database.py`):**
- Uses `is_unique_violation` / `get_pg_constraint_name` from `core/database.py` and `get_tenant_or_403`, `get_current_billing_period`, `is_cancelled_in_current_period`, `get_paid_total_for_period`, `compute_pending_balance`, `compute_fee_status`, and `get_subscription_balance_summary` from `balance.py`, plus shared `BalanceSummarySchema` from `payments/schemas.py`.

**Backend Endpoints (`backend/app/modules/payments/{schemas,service,router}.py`, protected by `CurrentUserDep` + `TenantDbDep`):**
- `POST /api/v1/payments` (`201` on insert, `200` on idempotent replay) — `billing_period` defaults to `current_period` (rejects `day != 1` with `422` and `billing_period != current_period` with `400` in v1.0); rejects blank/whitespace `idempotency_key` (`422`). Checks `idempotency_key` before locking, **locks `Customer` (`FOR SHARE`) then `Subscription` (`FOR UPDATE`)** (preserving global lock hierarchy), re-checks `idempotency_key` under the lock so concurrent full-balance retries replay `200`, and executes `db.add(payment)` + `db.flush()` inside `begin_nested()` (returning `200` if `subscription_id`, `amount`, `payment_method`, `note`, `source`, and explicit `billing_period` match, `409` if payload differs). Allows payments on `active`/`past_due` subscriptions and on `cancelled` subscriptions **only** when `is_cancelled_in_current_period(...)` is true and `pending_balance > 0`; rejects prior-month cancelled subscriptions with `400`. Rejects `amount <= 0` or `amount > pending_balance` (`400`), inserts into `payments`, and when `SHEETS_SYNC_WEBHOOK_URL` is configured (`https` enforced outside `development`), fetches `Plan.name`, builds a plain payload dict inside the transaction, and queues a FastAPI `BackgroundTask` (`follow_redirects=False`) with `X-Automation-Secret`.
- `GET /api/v1/subscriptions/{id}/payments` (`200`) — Reverse-chronological (`paid_at DESC`) list of payments plus current-month balance summary and server-computed `can_record_payment` boolean (prior-period cancelled / expired subscriptions report `pending_balance = "0.00"`, `fee_status = "paid"`, `can_record_payment = false`).

**Frontend (`frontend/src/modules/payments/{RecordPaymentDrawer,FeeSummaryCard}.tsx`, `CustomerDetailPage.tsx`):**
- `RecordPaymentDrawer` uses `FeeSummaryCard` (`agreed_price`, `paid_this_month`, `pending_balance`), integer-cent `compareMoney` / `validateMoneyInput(..., { allowZero: false })`, `Escape` closing, and per-open UUID `idempotency_key` (regenerated on `subscriptionId` change or post-error input edits).
- `CustomerDetailPage` drives `"Record Payment"` and `"Settle Exit Balance"` strictly from server `can_record_payment`, allows switching `"View Ledger"` across any subscription in `Subscription History`, and displays `billing_period` in `Payment History`.

**Tests (`backend/tests/test_payments.py`):** Partial flow (`5000 -> 2000 -> 3000 -> paid`), `400` on overpayment or prior-cancelled subscription, current-month cancelled settlement allowed, `422` on non-1st `billing_period` and whitespace `idempotency_key`, idempotency replay `200` (including concurrent full-balance collision) vs mismatch `409`, grace day `<= grace` (`due`) vs `> grace` (`overdue`), `SHEETS_SYNC_WEBHOOK_URL` config validation & mocked dispatch (`X-Automation-Secret`, no replay dispatch), and cross-tenant RLS/idempotency isolation.

---

### M6 — Dashboard & Basic Reports (Safe Rollout Milestone)

**Backend (`backend/app/modules/dashboard/{schemas,service,router}.py`, protected by `CurrentUserDep` + `TenantDbDep`):**
- `GET /api/v1/dashboard/summary` — Computes in `tenants.timezone` for `current_period`:
  - `active_students_count`: `customers` where `status = 'active'`
  - `collected_this_month`: `SUM(payments.amount)` for `billing_period = current_period`
  - `total_pending`: `SUM(agreed_price - paid_this_month)` across active subscriptions **plus** current-month cancelled subscriptions with `pending_balance > 0`
  - `overdue_count`: count of active subscriptions with `fee_status == 'overdue'`
- `GET /api/v1/dashboard/students?tab=all|paid|partial|unpaid|former`
  - `all`: all `active` customers (`paid`, `partial`, `due`, `overdue`, `no_plan`); if a `no_plan` active student or `former` inactive student has current-period cancelled subscriptions with `pending_balance > 0`, expose `settleable_subscription_id`, `pending_balance`, and the per-subscription `exit_balances` breakdown so `RecordPaymentDrawer` can settle any exit balance independently (including when a student re-enrolls after leaving an earlier balance unpaid).
  - `paid`: `active` customers with active subscription and `fee_status == 'paid'`
  - `partial`: `active` customers with active subscription and `fee_status == 'partial'`
  - `unpaid`: `active` customers with active subscription and `fee_status IN ('due', 'overdue')`
  - `former`: `inactive` customers (`agreed_price` / `pending_balance` populated if a current-period cancelled subscription has `pending_balance > 0`, else `null`; `paid_this_month = SUM(payments)` across all customer payments for `current_period`, `fee_status = 'former'`, plus `exit_balances` breakdown).
  - **Math Guarantee:** `count(paid) + count(partial) + count(unpaid) == count(active students with active subscription)`.

**Migrations & Indexes (`0006_dashboard_indexes.py`):**
- Adds composite index `ix_payments_tenant_period_sub` on `payments (tenant_id, billing_period, subscription_id)` and partial index `ix_subscriptions_tenant_cancelled_at` on `subscriptions (tenant_id, cancelled_at) WHERE status = 'cancelled'`.

**Frontend (`frontend/src/modules/dashboard/DashboardPage.tsx`, `frontend/src/lib/feeStatus.ts`):**
- 4 KPI cards + 5 URL-synced filter tabs + independent `"Record Payment"` and `"Settle Exit Balance"` actions opening M5's `RecordPaymentDrawer` (refreshes summary + table on success).

**Tests (`backend/tests/test_dashboard.py`):** Seeds Paid, Zero-Price Paid, Partial, Re-enrolled Active + Unpaid Exit Balance, Due/Overdue, `no_plan` (with & without unpaid exit), `former` (with & without unpaid prior-period/current-period exit), and inactive tenant `403`; asserts KPI math == tab row counts across deterministic grace-day `5` vs `6` and day-1 `grace_period_days=0` boundaries.

---

### M7 — Automation Layer (n8n + WhatsApp + Google Sheets)

**Security & DB Context Rules:**
1. Every `/api/v1/automation/*` route requires header `X-Automation-Secret` verified via `hmac.compare_digest` against `settings.AUTOMATION_SECRET` (`503` if unset, `401` if invalid) and uses `DbDep` initially.
2. `POST /api/v1/automation/commands/parse-and-execute` requires `owner_whatsapp_number` and `whatsapp_message_id`, resolves active tenant via `SECURITY DEFINER` function `automation_get_tenant_by_whatsapp(p_phone TEXT)` (returns `403` if unmatched/inactive), and calls `set_tenant_context(db, tenant_id)`.
3. `GET /api/v1/automation/reminders/due` and `POST /api/v1/automation/reminders/mark-sent` enumerate active tenants (`is_active = true`) via `SECURITY DEFINER` function `automation_list_active_tenants()` and open a fresh `session_factory()` session per tenant with `set_tenant_context(db, tenant_id)`.

**New Tables in M7 Migration (`0007_automation_tables.py`, both with `FORCE ROW LEVEL SECURITY`):**
- `automation_pending_prompts`: `id UUID PK`, `tenant_id UUID FK`, `owner_phone VARCHAR(20)`, `command_type VARCHAR(10)`, `payload_json JSONB`, `candidates_json JSONB`, `expires_at TIMESTAMPTZ` (5-min TTL), `resolved_at TIMESTAMPTZ NULL`, `created_at TIMESTAMPTZ`. Locked with `FOR UPDATE` and stamped `resolved_at = now()` on consumption (or invalidated when the owner sends a new command) so `"1"` cannot execute twice.
- `reminder_logs`: `id UUID PK`, `tenant_id UUID FK`, `customer_id UUID FK`, `billing_period DATE`, `sent_date DATE`, `sent_at TIMESTAMPTZ`, `UNIQUE (tenant_id, customer_id, billing_period, sent_date)`.

**Endpoints & n8n Workflows:**
- `POST /api/v1/automation/commands/parse-and-execute`: Matches students on `phone` OR `guardian_phone` (active students for `PRICE`/`LEFT`; active students plus inactive students with unpaid current-month exit balances for `PAID`). Supports `PAID <phone> <amount>` (records `payment_method='cash'`, `source='whatsapp'`, `idempotency_key=whatsapp_message_id`), `PRICE <phone> <new_price> [note]` (`maxsplit=3`, preserves existing `discount_note` when `[note]` omitted), `LEFT <phone> [reason]` (`maxsplit=2`, marks student `inactive` + cancels subscription), or strict ASCII choice `1..N`. Formats currency using `tenant.currency` and sends receipt to `guardian_phone or customer.phone`.
- `GET /api/v1/automation/reminders/due`: Filters active tenants during local hours `10..12` past `grace_period_days`, returning students with `pending_balance > 0` (active subscriptions + unpaid current-month exit balances) not in `reminder_logs` for `local_today` (`recipient_phone = guardian_phone or customer.phone`).
- `POST /api/v1/automation/reminders/mark-sent`: Accepts `{ tenant_id, customer_id, billing_period, sent_date }` (or list), pre-validates tenant activity + customer ownership, and inserts into `reminder_logs` (`ON CONFLICT DO NOTHING ... RETURNING id`) inside each tenant's RLS context.
- `n8n/`: `inbound_commands.json` (verified inbound webhook secret + `$json.body.*`), `daily_reminders.json` (`0 * * * *` cron, non-empty filter, `SplitInBatches(1)` + error continuation per-item `mark-sent`), and `sheets_sync.json` (`responseNode` fail-closed `X-Automation-Secret` check + M5's post-commit `BackgroundTask` payload).

**Tests (`backend/tests/test_automation.py`):** Secret `503`/`401`, non-owner `403`, `PAID`/`PRICE`/`LEFT` execution, exit balance settlement via `PAID` + reminders, sibling `1..N` disambiguation + double-reply/expiry/invalidation guards, idempotent `whatsapp_message_id`, reminder deduplication, and direct PostgreSQL RLS isolation.
