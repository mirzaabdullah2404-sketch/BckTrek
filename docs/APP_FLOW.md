# Application Flow Document — Membership & Subscription Management Platform (v1.0)

**Purpose:** End-to-end functional and technical flow reference for owners, project managers, and engineers.  
**Architecture:** React + Vite SPA (`frontend/`) -> FastAPI Modular Monolith (`backend/`) -> PostgreSQL with Row-Level Security (RLS) + n8n Workflows (`n8n/`).

---

## 1. High-Level System Architecture

```mermaid
flowchart LR
    OwnerBrowser["Academy Owner (React Web App)"] -->|"Bearer JWT (24h TTL)"| FastAPI["FastAPI API Server (/api/v1/*)"]
    OwnerWhatsApp["Owner WhatsApp Chat"] -->|"Webhook + X-Webhook-Secret"| N8nInbound["n8n: inbound_commands.json"]
    N8nInbound -->|"POST /commands/parse-and-execute + X-Automation-Secret"| FastAPI
    N8nCron["n8n: daily_reminders.json (Hourly Cron 0 * * * *)"] -->|"GET /reminders/due + POST /reminders/mark-sent"| FastAPI
    FastAPI -->|"Set app.current_tenant_id (RLS)"| Postgres[("PostgreSQL (Supabase / RLS Enforced)")]
    FastAPI -->|"Post-Commit BackgroundTask + X-Automation-Secret"| N8nSheets["n8n: sheets_sync.json"]
    N8nSheets -->|"Append Row (11 Fields)"| Sheets["Google Sheets Ledger Mirror"]
```

---

## 2. Frontend Screen Navigation Flow

Authenticated users land on `/dashboard`. Unauthenticated users are redirected to `/login` (with an option to switch to `/register`).

```mermaid
flowchart TD
    Entry["App Entry (/)"] -->|"Check JWT Token"| AuthGate{"Authenticated?"}
    AuthGate -->|"No"| Login["/login (LoginPage)"]
    AuthGate -->|"Yes"| Dashboard["/dashboard (DashboardPage)"]
    Login <-->|"Switch Link"| Register["/register (RegisterPage)"]
    Register -->|"Success"| Dashboard
    Login -->|"Success"| Dashboard

    subgraph Nav["Top Navigation Bar"]
        Dashboard
        Students["/customers (CustomersPage)"]
        Plans["/plans (PlansPage)"]
        Settings["/settings (WorkspaceSettingsPage)"]
    end

    Dashboard -->|"Click Record Payment or Settle Exit Balance"| PayDrawer["RecordPaymentDrawer"]
    Dashboard -->|"Click Student Name or View"| StudentDetail["/customers/:customerId (CustomerDetailPage)"]
    Students -->|"Click Add or Edit Student"| StudentModal["Add / Edit Student Modal"]
    Students -->|"Click Mark as Left"| LeaveModal["Mark as Left Modal (checks exit-summary)"]
    Students -->|"Click Student Name or View"| StudentDetail

    StudentDetail -->|"Click Assign Plan or Edit Price"| AssignModal["AssignPlanModal"]
    StudentDetail -->|"Click Cancel Plan"| CancelModal["CancelSubscriptionModal (checks exit-summary)"]
    StudentDetail -->|"Click Record Payment or Settle Exit Balance"| PayDrawer
```

---

## 3. Authentication & Multi-Tenant Request Isolation Flow

Every tenant table (`users`, `plans`, `customers`, `subscriptions`, `payments`, `automation_pending_prompts`, `reminder_logs`, and `tenants`) enforces PostgreSQL `FORCE ROW LEVEL SECURITY`.

```mermaid
sequenceDiagram
    participant Client as React App
    participant API as FastAPI Router
    participant DB as PostgreSQL (app_user, NOBYPASSRLS)

    alt Registration or Login
        Client->>API: POST /api/v1/auth/register or /login
        API->>DB: Call SECURITY DEFINER helper (auth_register_tenant_owner / auth_get_user_by_email)
        DB-->>API: Return tenant_id, user_id, role
        API-->>Client: 201 or 200 with HS256 JWT + Workspace
    else Normal Tenant Request
        Client->>API: Request + Authorization: Bearer <JWT>
        API->>API: Decode JWT -> extract tenant_id
        API->>DB: SELECT set_config('app.current_tenant_id', tenant_id, true) & check is_active
        alt Workspace inactive or missing
            DB-->>API: is_active = false
            API-->>Client: 403 Forbidden
        else Workspace active
            DB-->>API: Execute RLS-scoped queries
            API-->>Client: JSON Response
        end
    end
```

---

## 4. Core Business Lifecycle: Onboarding, Enrollment & Exit

### 4.1 Plan & Student Setup (M2 & M3)

```mermaid
flowchart TD
    Start["Owner Logged In"] --> Settings["Configure Workspace Settings (/settings): Currency, Timezone, WhatsApp, Grace Days (0..28)"]
    Settings --> CreatePlan["Create Reusable Plan (/plans): e.g. 'Full Science' = 5000.00"]
    CreatePlan --> ArchivePlan{"Need to retire a plan?"}
    ArchivePlan -->|"Yes (is_active = false)"| HidePlan["Archived: hidden from new enrollments; existing subscriptions unchanged"]

    CreatePlan --> AddStudent["Add Student (/customers): Name, Phone, Optional Guardian Phone (Siblings can share guardian_phone)"]
    AddStudent --> Assign["Open Student Profile -> Assign Plan"]
```

### 4.2 Subscription & Pricing Rules (M4)

- One active subscription (`active` or `past_due`) is allowed per student at a time (`uq_subscriptions_one_active_per_customer`).
- When enrolling a student, `agreed_price` is copied from `plan.default_price` and can be edited with an optional `discount_note` (sibling or custom discounts).
- Editing a base plan's `default_price` later never alters existing students' locked `agreed_price`.
- Editing `agreed_price` on an active subscription via `PATCH /api/v1/subscriptions/{id}` rejects values lower than `paid_this_month` (`400 Bad Request`).
- Hard deletes are disabled across Plans (`is_active = false`), Students (`status = 'inactive'`), Subscriptions (`status = 'cancelled'`), and Payments (append-only).

### 4.3 Student Deactivation & Exit Balance Flow (M3 + M4 + M5)

```mermaid
flowchart TD
    MarkLeft["Owner clicks 'Mark as Left' or 'Cancel Plan'"] --> CheckExit["GET /api/v1/subscriptions/{id}/exit-summary"]
    CheckExit --> ShowBalance["Modal shows: Agreed Fee, Paid This Month, Exit Pending Balance"]
    ShowBalance -->|"Need fee waiver?"| WaiverNote["Cancel and use 'Edit Price' first (cancelled plans are locked)"]
    ShowBalance -->|"Confirm"| Deactivate["PATCH /customers/{id} (status='inactive') or POST /subscriptions/{id}/cancel"]
    Deactivate --> SetCancelled["Subscription marked 'cancelled' with cancelled_at timestamp"]
    SetCancelled --> SameMonthCheck{"Is pending_balance > 0 in current billing month?"}
    SameMonthCheck -->|"Yes"| SettleAllowed["Allowed to settle exit balance via Record Payment / Settle Exit Balance / WhatsApp PAID"]
    SameMonthCheck -->|"No / Prior billing month"| Locked["Further payments rejected (400)"]
```

---

## 5. Payments Ledger & Fee Status Calculation Flow (M5)

Payments are **append-only** rows in `payments`. Every balance is computed dynamically in the tenant's local timezone (`tenants.timezone`) for `current_period = YYYY-MM-01`.

### 5.1 Fee Status State Machine

```mermaid
stateDiagram-v2
    [*] --> Due: Subscription created (paid = 0, local_day <= grace_period_days)
    Due --> Partial: Record partial payment (0 < paid < agreed_price)
    Due --> Overdue: Local day > grace_period_days (paid = 0)
    Overdue --> Partial: Record partial payment (0 < paid < agreed_price)
    Partial --> Paid: Final installment recorded (pending = 0.00)
    Due --> Paid: Full payment recorded (or agreed_price = 0.00)
    Overdue --> Paid: Full payment recorded
    Due --> Cancelled: Plan cancelled or Student marked inactive
    Partial --> Cancelled: Plan cancelled or Student marked inactive (exit settlement allowed in same month)
    Overdue --> Cancelled: Plan cancelled or Student marked inactive (exit settlement allowed in same month)
    Paid --> Cancelled: Plan cancelled or Student marked inactive (no remaining balance)
```

### 5.2 Record Payment & Idempotency Transaction Flow

```mermaid
sequenceDiagram
    participant UI as Web Drawer or WhatsApp
    participant Service as payments/service.py
    participant DB as PostgreSQL
    participant Hook as BackgroundTask (Sheets Sync)

    UI->>Service: POST /api/v1/payments (subscription_id, amount, method, idempotency_key)
    Service->>DB: Fast idempotency check by (tenant_id, idempotency_key)
    alt Found before locks
        DB-->>Service: Existing Payment row
        Service-->>UI: Compare details -> 200 OK (replay) or 409 Conflict (mismatch)
    else Not found yet
        Service->>DB: Lock Customer (FOR SHARE) -> Lock Subscription (FOR UPDATE)
        Service->>DB: Re-check idempotency_key under lock (prevents concurrent full-balance 400)
        Service->>Service: Validate current billing month, payable status, amount <= pending_balance
        Service->>DB: BEGIN SAVEPOINT -> INSERT Payment (catches 23505 race -> 200 replay)
        Service->>DB: COMMIT PostgreSQL transaction
        opt SHEETS_SYNC_WEBHOOK_URL & AUTOMATION_SECRET configured
            Service->>Hook: Enqueue dispatch_sheets_sync (POST + X-Automation-Secret)
        end
        Service-->>UI: 201 Created (PaymentRecordResult)
    end
```

---

## 6. Dashboard & Reconciliation Flow (M6)

`DashboardPage` (`GET /api/v1/dashboard/summary` and `GET /api/v1/dashboard/students?tab=...`) enforces strict math reconciliation:
- `active_students_count`: All students with `status = 'active'`.
- `collected_this_month`: Total payments recorded for the current `YYYY-MM-01` billing period.
- `total_pending`: Remaining balances across all active subscriptions **plus** current-month cancelled subscriptions with `pending_balance > 0`.
- `overdue_count`: Count of active subscriptions with `fee_status = 'overdue'`.
- **Tab Partition Rule:** `count(paid) + count(partial) + count(unpaid) == count(active students with an active subscription)`.

```mermaid
flowchart TD
    Students["All Tenant Customers"] --> IsActive{"Customer status?"}
    IsActive -->|"inactive"| TabFormer["Tab: Former / Inactive (fee_status = 'former', exposes settleable exit_balances if pending > 0)"]
    IsActive -->|"active"| HasSub{"Has active subscription?"}
    HasSub -->|"No"| NoPlan["Included in 'All Active' only (fee_status = 'no_plan', exposes settleable exit_balances if pending > 0)"]
    HasSub -->|"Yes"| StatusCheck{"fee_status"}
    StatusCheck -->|"paid"| TabPaid["Tab: Paid (and All Active)"]
    StatusCheck -->|"partial"| TabPartial["Tab: Partial (and All Active)"]
    StatusCheck -->|"due or overdue"| TabUnpaid["Tab: Unpaid (and All Active)"]
```

---

## 7. Automation Layer Flows (M7 — n8n + WhatsApp + Google Sheets)

All automation routes (`/api/v1/automation/*`) require header `X-Automation-Secret` verified with constant-time comparison (`503` if unconfigured, `401` if invalid).

### 7.1 Inbound WhatsApp Owner Commands (`inbound_commands.json`)

Supported commands:
- `PAID <phone> <amount>` (records cash payment with `source = 'whatsapp'`, `idempotency_key = whatsapp_message_id`)
- `PRICE <phone> <new_price> [note]` (updates `agreed_price`, preserves `discount_note` if `[note]` omitted)
- `LEFT <phone> [reason]` (marks student `inactive` and cancels active subscription)

```mermaid
flowchart TD
    Msg["Inbound Webhook POST + X-Webhook-Secret"] --> OwnerLookup["SECURITY DEFINER: automation_get_tenant_by_whatsapp(owner_phone)"]
    OwnerLookup -->|"Unmatched or inactive"| Deny["403 Forbidden"]
    OwnerLookup -->|"Active Workspace"| SetRLS["Set tenant RLS context"]
    SetRLS --> IsDigit{"Message is ASCII digits (1..N)?"}

    IsDigit -->|"Yes"| LockPrompt["Lock latest open automation_pending_prompts row FOR UPDATE"]
    LockPrompt -->|"Missing or expired (>5 min)"| ReplyNone["Reply: Not found or expired (ok=false)"]
    LockPrompt -->|"Valid choice"| ResolvePrompt["Stamp resolved_at = now() -> Execute stored PAID/PRICE/LEFT"]

    IsDigit -->|"No"| ClearOld["Invalidate any open prompts for this owner -> Parse Command"]
    ClearOld --> MatchPhone["Match active students (or unpaid exit balance for PAID) by phone / guardian_phone"]
    MatchPhone -->|"0 matches"| ReplyNotFound["Reply: Student not found"]
    MatchPhone -->|"1 match"| ExecuteCmd["Execute PAID / PRICE / LEFT directly"]
    MatchPhone -->|">1 matches (Siblings)"| CreatePrompt["Save 5-min pending prompt -> Reply numbered candidate list"]

    ExecuteCmd -->|"New PAID recorded"| SendReceipts["Return owner reply_text + parent receipt_text (to guardian_phone or phone)"]
    ExecuteCmd -->|"Replay / PRICE / LEFT"| SendOwnerOnly["Return owner reply_text only (no duplicate parent receipt)"]
```

### 7.2 Automated Fee Reminders (`daily_reminders.json`)

```mermaid
sequenceDiagram
    participant Cron as n8n Hourly Cron (0 * * * *)
    participant API as FastAPI (/api/v1/automation/reminders/*)
    participant DB as PostgreSQL (Per-Tenant RLS Sessions)
    participant WA as WhatsApp Send API

    Cron->>API: GET /reminders/due + X-Automation-Secret
    API->>DB: Call automation_list_active_tenants()
    loop For each active tenant
        API->>API: Check local hour in 10..12 AND local_day > grace_period_days
        opt Eligible window
            API->>DB: Open tenant RLS session -> find unpaid balances not in reminder_logs for today
        end
    end
    API-->>Cron: List of due students (recipient_phone = guardian_phone or phone)

    loop SplitInBatches (1 student at a time)
        Cron->>WA: Send reminder message
        alt Send succeeded (2xx)
            Cron->>API: POST /reminders/mark-sent (tenant_id, customer_id, billing_period, sent_date)
            API->>DB: INSERT INTO reminder_logs ON CONFLICT DO NOTHING
        else Send failed (onError continue)
            Cron->>Cron: Skip mark-sent so next eligible hourly run can retry
        end
    end
```

### 7.3 Google Sheets Backup Sync (`sheets_sync.json`)

```mermaid
flowchart LR
    Commit["M5/M7 Payment Committed in PostgreSQL"] --> Queue["BackgroundTask: dispatch_sheets_sync"]
    Queue -->|"POST payload + X-Automation-Secret"| Hook["n8n Webhook (responseMode = responseNode)"]
    Hook --> Verify{"Secret non-empty AND matches X-Automation-Secret?"}
    Verify -->|"No"| R401["Respond 401 Unauthorized"]
    Verify -->|"Yes"| Append["Append Row to Google Sheets ('Payments' tab)"]
    Append --> R200["Respond 200 OK"]
```

---

## 8. Complete API Endpoint Map

| Module | Endpoint | Auth Mechanism | Purpose |
| :--- | :--- | :--- | :--- |
| **System** | `GET /health` | Public | Database connectivity check (`SELECT 1`) |
| **M1** | `POST /api/v1/auth/register` | Public (`SECURITY DEFINER`) | Create workspace + owner user, return JWT |
| **M1** | `POST /api/v1/auth/login` | Public (`SECURITY DEFINER`) | Authenticate owner, return JWT |
| **M1** | `GET /api/v1/auth/me` | Bearer JWT + RLS | Current owner and workspace profile |
| **M1** | `GET` / `PATCH /api/v1/workspace` | Bearer JWT + RLS | View or update workspace settings |
| **M2** | `GET` / `POST /api/v1/plans`, `PATCH /api/v1/plans/{id}` | Bearer JWT + RLS | List, create, update, archive fee plans |
| **M3** | `GET` / `POST /api/v1/customers`, `GET` / `PATCH /api/v1/customers/{id}` | Bearer JWT + RLS | Manage students, guardian info, active/inactive status |
| **M4** | `GET` / `POST /api/v1/subscriptions`, `PATCH /api/v1/subscriptions/{id}` | Bearer JWT + RLS | Enroll student, customize agreed fee & discount note |
| **M4** | `GET /api/v1/subscriptions/{id}/exit-summary`, `POST .../cancel` | Bearer JWT + RLS | Inspect current-month exit balance and cancel plan |
| **M5** | `POST /api/v1/payments`, `GET /api/v1/subscriptions/{id}/payments` | Bearer JWT + RLS | Append cash/bank installment and read ledger + status |
| **M6** | `GET /api/v1/dashboard/summary`, `GET /api/v1/dashboard/students` | Bearer JWT + RLS | KPI totals and 5-tab student fee report |
| **M7** | `POST /api/v1/automation/commands/parse-and-execute` | `X-Automation-Secret` + Tenant Phone RLS | Parse & execute WhatsApp `PAID`/`PRICE`/`LEFT`/`1..N` |
| **M7** | `GET /api/v1/automation/reminders/due`, `POST /api/v1/automation/reminders/mark-sent` | `X-Automation-Secret` + Per-Tenant RLS | List unnotified debtors and log daily sends |
