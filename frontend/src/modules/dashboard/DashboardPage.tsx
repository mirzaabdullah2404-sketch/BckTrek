import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";

import { ApiError, apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { feeStatusBadgeClass, feeStatusLabel } from "../../lib/feeStatus";
import { compareMoney, formatCurrency } from "../../lib/money";
import { RecordPaymentDrawer } from "../payments/RecordPaymentDrawer";
import { AssignPlanModal } from "../subscriptions/AssignPlanModal";
import type { DashboardExitBalance, DashboardStudentRow, DashboardSummary, DashboardTab } from "./types";

const DASHBOARD_TABS: Array<{ key: DashboardTab; label: string }> = [
  { key: "all", label: "All Active" },
  { key: "paid", label: "Paid" },
  { key: "partial", label: "Partial" },
  { key: "unpaid", label: "Unpaid" },
  { key: "former", label: "Former / Inactive" },
];

function parseTab(raw: string | null): DashboardTab {
  if (raw && DASHBOARD_TABS.some((t) => t.key === raw)) {
    return raw as DashboardTab;
  }
  return "all";
}

export function DashboardPage() {
  const { workspace } = useAuth();
  const currency = workspace?.currency ?? "PKR";
  const [searchParams, setSearchParams] = useSearchParams();
  const tab = parseTab(searchParams.get("tab"));

  const [summary, setSummary] = useState<DashboardSummary | null>(null);
  const [rows, setRows] = useState<DashboardStudentRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [planTarget, setPlanTarget] = useState<{
    customerId: string;
    customerName: string;
  } | null>(null);

  const [drawerRow, setDrawerRow] = useState<{
    subscriptionId: string;
    studentName: string;
    planName: string;
    agreedPrice: string;
    paidThisMonth: string;
    pendingBalance: string;
  } | null>(null);

  const requestIdRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const activeTabRef = useRef<DashboardTab>(tab);

  const loadDashboard = useCallback(
    async (targetTab: DashboardTab, options?: { silent?: boolean }) => {
      abortRef.current?.abort();
      const controller = new AbortController();
      abortRef.current = controller;
      const reqId = ++requestIdRef.current;

      if (!options?.silent) {
        setLoading(true);
        if (activeTabRef.current !== targetTab) {
          setRows([]);
        }
      }
      activeTabRef.current = targetTab;
      setError(null);
      try {
        const [summaryData, studentsData] = await Promise.all([
          apiRequest<DashboardSummary>("/api/v1/dashboard/summary", {
            signal: controller.signal,
          }),
          apiRequest<DashboardStudentRow[]>(`/api/v1/dashboard/students?tab=${targetTab}`, {
            signal: controller.signal,
          }),
        ]);
        if (reqId === requestIdRef.current && !controller.signal.aborted) {
          setSummary(summaryData);
          setRows(studentsData);
        }
      } catch (err) {
        if (
          controller.signal.aborted ||
          (err instanceof DOMException && err.name === "AbortError")
        ) {
          return;
        }
        if (reqId === requestIdRef.current) {
          setRows([]);
          setError(err instanceof ApiError ? err.message : "Failed to load dashboard.");
        }
      } finally {
        if (reqId === requestIdRef.current && !controller.signal.aborted) {
          setLoading(false);
        }
      }
    },
    [],
  );

  useEffect(() => {
    loadDashboard(tab);
    return () => abortRef.current?.abort();
  }, [tab, loadDashboard]);

  function handleTabChange(nextTab: DashboardTab) {
    if (nextTab === "all") {
      setSearchParams({}, { replace: true });
    } else {
      setSearchParams({ tab: nextTab }, { replace: true });
    }
  }

  function openActivePaymentDrawer(row: DashboardStudentRow) {
    if (!row.subscription_id || !row.agreed_price || !row.pending_balance) return;
    setDrawerRow({
      subscriptionId: row.subscription_id,
      studentName: row.full_name,
      planName: row.plan_name ?? "Subscription",
      agreedPrice: row.agreed_price,
      paidThisMonth: row.paid_this_month,
      pendingBalance: row.pending_balance,
    });
  }

  function openExitPaymentDrawer(studentName: string, exitItem: DashboardExitBalance) {
    setDrawerRow({
      subscriptionId: exitItem.subscription_id,
      studentName,
      planName: exitItem.plan_name,
      agreedPrice: exitItem.agreed_price,
      paidThisMonth: exitItem.paid_this_month,
      pendingBalance: exitItem.pending_balance,
    });
  }

  return (
    <div className="space-y-6">
      <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Dashboard</h1>
          <p className="mt-1 text-sm text-slate-600">
            Monthly collections and fee status overview
            {summary ? ` (${summary.billing_period.slice(0, 7)})` : ""}.
          </p>
        </div>
        <Link
          to="/customers"
          className="inline-flex items-center justify-center rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50"
        >
          Manage Students
        </Link>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-center justify-between gap-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={() => loadDashboard(tab)}
            className="rounded-md border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-700 hover:bg-red-100"
          >
            Retry
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Active Students
          </div>
          <div className="mt-2 text-2xl font-semibold text-slate-900">
            {summary ? summary.active_students_count : "—"}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Collected This Month
          </div>
          <div className="mt-2 text-2xl font-semibold text-emerald-700">
            {summary ? formatCurrency(summary.collected_this_month, currency) : "—"}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Total Pending
          </div>
          <div className="mt-2 text-2xl font-semibold text-amber-700">
            {summary ? formatCurrency(summary.total_pending, currency) : "—"}
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
          <div className="text-xs font-medium uppercase tracking-wide text-slate-500">
            Overdue Plans
          </div>
          <div
            className={`mt-2 text-2xl font-semibold ${
              summary && summary.overdue_count > 0 ? "text-red-700" : "text-slate-900"
            }`}
          >
            {summary ? summary.overdue_count : "—"}
          </div>
        </div>
      </div>

      <div className="border-b border-slate-200 flex flex-wrap gap-4">
        {DASHBOARD_TABS.map((item) => {
          const active = tab === item.key;
          return (
            <button
              key={item.key}
              type="button"
              onClick={() => handleTabChange(item.key)}
              className={`pb-2.5 text-sm font-medium border-b-2 ${
                active
                  ? "border-slate-900 text-slate-900"
                  : "border-transparent text-slate-500 hover:text-slate-800"
              }`}
            >
              {item.label}
            </button>
          );
        })}
      </div>

      <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        {loading ? (
          <div className="p-8 text-center text-sm text-slate-500">Loading dashboard...</div>
        ) : error ? (
          <div className="p-8 text-center text-sm text-slate-500">
            Unable to display students for this tab right now.
          </div>
        ) : rows.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-500">
            No students match this filter.
          </div>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-4 py-3 font-medium">Student</th>
                <th className="px-4 py-3 font-medium">Plan</th>
                <th className="px-4 py-3 font-medium">Agreed Fee</th>
                <th className="px-4 py-3 font-medium">Paid</th>
                <th className="px-4 py-3 font-medium">Pending</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="px-4 py-3 font-medium text-right">Action</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {rows.map((row) => {
                const canPayActive =
                  row.subscription_id !== null &&
                  row.pending_balance !== null &&
                  compareMoney(row.pending_balance, "0.00") > 0;
                const showExitLabelSuffix = row.exit_balances.length > 1;

                return (
                  <tr key={row.customer_id} className="hover:bg-slate-50">
                    <td className="px-4 py-3">
                      <Link
                        to={`/customers/${row.customer_id}`}
                        className="font-medium text-slate-900 hover:underline"
                      >
                        {row.full_name}
                      </Link>
                      <div className="text-xs text-slate-500">{row.phone}</div>
                    </td>
                    <td className="px-4 py-3 text-slate-700">{row.plan_name ?? "—"}</td>
                    <td className="px-4 py-3 text-slate-700">
                      {row.agreed_price !== null
                        ? formatCurrency(row.agreed_price, currency)
                        : "—"}
                    </td>
                    <td className="px-4 py-3 text-slate-700">
                      {formatCurrency(row.paid_this_month, currency)}
                    </td>
                    <td className="px-4 py-3 font-medium text-slate-900">
                      {row.pending_balance !== null
                        ? formatCurrency(row.pending_balance, currency)
                        : "—"}
                    </td>
                    <td className="px-4 py-3">
                      <span
                        className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${feeStatusBadgeClass(
                          row.fee_status,
                        )}`}
                      >
                        {feeStatusLabel(row.fee_status)}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
                        {canPayActive && (
                          <button
                            type="button"
                            onClick={() => openActivePaymentDrawer(row)}
                            className="rounded-md bg-slate-900 px-2.5 py-1 text-xs font-medium text-white hover:bg-slate-800"
                          >
                            Record Payment
                          </button>
                        )}
                        {row.exit_balances.map((exitItem) => (
                          <button
                            key={exitItem.subscription_id}
                            type="button"
                            onClick={() => openExitPaymentDrawer(row.full_name, exitItem)}
                            className="rounded-md bg-amber-700 px-2.5 py-1 text-xs font-medium text-white hover:bg-amber-800"
                          >
                            {showExitLabelSuffix
                              ? `Settle Exit (${exitItem.plan_name})`
                              : "Settle Exit Balance"}
                          </button>
                        ))}
                        {row.subscription_id === null && tab !== "former" && (
                          <button
                            type="button"
                            onClick={() =>
                              setPlanTarget({
                                customerId: row.customer_id,
                                customerName: row.full_name,
                              })
                            }
                            className="rounded-md bg-slate-900 px-2.5 py-1 text-xs font-medium text-white hover:bg-slate-800"
                          >
                            Build Plan
                          </button>
                        )}
                        <Link
                          to={`/customers/${row.customer_id}`}
                          className="inline-block rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                        >
                          View
                        </Link>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {drawerRow && (
        <RecordPaymentDrawer
          subscriptionId={drawerRow.subscriptionId}
          studentName={drawerRow.studentName}
          planName={drawerRow.planName}
          agreedPrice={drawerRow.agreedPrice}
          paidThisMonth={drawerRow.paidThisMonth}
          pendingBalance={drawerRow.pendingBalance}
          onClose={() => setDrawerRow(null)}
          onRecorded={() => {
            setDrawerRow(null);
            loadDashboard(tab, { silent: true });
          }}
        />
      )}

      {planTarget && (
        <AssignPlanModal
          customerId={planTarget.customerId}
          customerName={planTarget.customerName}
          onClose={() => setPlanTarget(null)}
          onSaved={() => {
            setPlanTarget(null);
            void loadDashboard(tab, { silent: true });
          }}
        />
      )}
    </div>
  );
}
