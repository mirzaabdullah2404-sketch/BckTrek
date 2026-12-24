import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";

import { ApiError, apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { feeStatusBadgeClass, feeStatusLabel } from "../../lib/feeStatus";
import { formatCurrency } from "../../lib/money";
import { FeeSummaryCard } from "../payments/FeeSummaryCard";
import { RecordPaymentDrawer } from "../payments/RecordPaymentDrawer";
import type { SubscriptionPaymentsResponse } from "../payments/types";
import { AssignPlanModal } from "../subscriptions/AssignPlanModal";
import { CancelSubscriptionModal } from "../subscriptions/CancelSubscriptionModal";
import type { Subscription } from "../subscriptions/types";
import type { CustomerDetail } from "./types";

export function CustomerDetailPage() {
  const { customerId } = useParams<{ customerId: string }>();
  const { workspace } = useAuth();
  const currency = workspace?.currency ?? "PKR";
  const timezone = workspace?.timezone ?? "Asia/Karachi";

  function formatDate(iso: string | null): string {
    if (!iso) return "—";
    try {
      return new Intl.DateTimeFormat("en-CA", {
        timeZone: timezone,
        year: "numeric",
        month: "short",
        day: "numeric",
      }).format(new Date(iso));
    } catch {
      return iso.slice(0, 10);
    }
  }

  const [customer, setCustomer] = useState<CustomerDetail | null>(null);
  const [subscriptions, setSubscriptions] = useState<Subscription[]>([]);
  const [selectedSubId, setSelectedSubId] = useState<string | null>(null);
  const [paymentSummary, setPaymentSummary] = useState<SubscriptionPaymentsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [ledgerError, setLedgerError] = useState<string | null>(null);

  const [assignModalMode, setAssignModalMode] = useState<"create" | "edit" | null>(null);
  const [cancelModalOpen, setCancelModalOpen] = useState(false);
  const [paymentDrawerSub, setPaymentDrawerSub] = useState<{
    id: string;
    planName: string;
    agreedPrice: string;
    paidThisMonth: string;
    pendingBalance: string;
  } | null>(null);

  const requestIdRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const customerRef = useRef<CustomerDetail | null>(null);
  const selectedSubIdRef = useRef<string | null>(null);
  customerRef.current = customer;
  selectedSubIdRef.current = selectedSubId;

  useEffect(() => {
    setCustomer(null);
    setSubscriptions([]);
    setSelectedSubId(null);
    setPaymentSummary(null);
    setAssignModalMode(null);
    setCancelModalOpen(false);
    setPaymentDrawerSub(null);
    setLoading(true);
    setError(null);
    setLedgerError(null);
  }, [customerId]);

  const loadCustomer = useCallback(async () => {
    if (!customerId) return;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const reqId = ++requestIdRef.current;

    if (!customerRef.current) {
      setLoading(true);
    }
    setError(null);
    setLedgerError(null);
    try {
      const [detailData, subHistory] = await Promise.all([
        apiRequest<CustomerDetail>(`/api/v1/customers/${customerId}`, {
          signal: controller.signal,
        }),
        apiRequest<Subscription[]>(`/api/v1/subscriptions?customer_id=${customerId}`, {
          signal: controller.signal,
        }),
      ]);

      const currentSelected = selectedSubIdRef.current;
      const selectedStillValid =
        currentSelected !== null && subHistory.some((s) => s.id === currentSelected);
      const focusSubId = selectedStillValid
        ? currentSelected
        : (detailData.active_subscription?.id ?? subHistory[0]?.id ?? null);

      const payData = focusSubId
        ? await apiRequest<SubscriptionPaymentsResponse>(
            `/api/v1/subscriptions/${focusSubId}/payments`,
            { signal: controller.signal },
          )
        : null;

      if (reqId === requestIdRef.current && !controller.signal.aborted) {
        setCustomer(detailData);
        setSubscriptions(subHistory);
        setSelectedSubId(focusSubId);
        setPaymentSummary(payData);
      }
    } catch (err) {
      if (controller.signal.aborted || (err instanceof DOMException && err.name === "AbortError")) {
        return;
      }
      if (reqId === requestIdRef.current) {
        setError(err instanceof ApiError ? err.message : "Failed to load student.");
      }
    } finally {
      if (reqId === requestIdRef.current && !controller.signal.aborted) {
        setLoading(false);
      }
    }
  }, [customerId]);

  async function handleSelectLedgerSubscription(subId: string) {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const reqId = ++requestIdRef.current;
    setSelectedSubId(subId);
    setLedgerError(null);
    try {
      const payData = await apiRequest<SubscriptionPaymentsResponse>(
        `/api/v1/subscriptions/${subId}/payments`,
        { signal: controller.signal },
      );
      if (reqId === requestIdRef.current && !controller.signal.aborted) {
        setPaymentSummary(payData);
      }
    } catch (err) {
      if (controller.signal.aborted || (err instanceof DOMException && err.name === "AbortError")) {
        return;
      }
      if (reqId === requestIdRef.current) {
        setLedgerError(
          err instanceof ApiError ? err.message : "Failed to load subscription ledger.",
        );
      }
    }
  }

  useEffect(() => {
    loadCustomer();
    return () => abortRef.current?.abort();
  }, [loadCustomer]);

  if (loading && !customer) {
    return <div className="text-sm text-slate-500">Loading student profile...</div>;
  }

  if (!customer) {
    return (
      <div className="space-y-4">
        <div
          role="alert"
          className="rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
        >
          {error ?? "Student not found."}
        </div>
        <Link to="/customers" className="text-sm font-medium text-slate-900 underline">
          Back to Students
        </Link>
      </div>
    );
  }

  const activeSub = customer.active_subscription;
  const focusSub =
    subscriptions.find((s) => s.id === (paymentSummary?.subscription_id ?? selectedSubId)) ??
    subscriptions.find((s) => s.id === activeSub?.id) ??
    subscriptions[0] ??
    null;
  const latestSub = subscriptions[0] ?? null;
  const hasSettleableExitBalance = Boolean(
    !activeSub &&
      latestSub &&
      latestSub.status === "cancelled" &&
      paymentSummary &&
      paymentSummary.subscription_id === latestSub.id &&
      paymentSummary.can_record_payment,
  );
  const canSettleSelectedCancelledSub = Boolean(
    focusSub &&
      focusSub.status === "cancelled" &&
      paymentSummary &&
      paymentSummary.subscription_id === focusSub.id &&
      paymentSummary.can_record_payment,
  );

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <div>
          <Link to="/customers" className="text-sm text-slate-500 hover:text-slate-900">
            ← Back to Students
          </Link>
          <h1 className="mt-1 text-2xl font-semibold text-slate-900">{customer.full_name}</h1>
        </div>
        <span
          className={`inline-flex items-center rounded-full px-3 py-1 text-xs font-medium ${
            customer.status === "active"
              ? "bg-emerald-50 text-emerald-700"
              : "bg-slate-100 text-slate-600"
          }`}
        >
          {customer.status === "active" ? "Active" : "Inactive"}
        </span>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-center justify-between gap-4 rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={loadCustomer}
            className="rounded-md border border-red-300 bg-white px-3 py-1 text-xs font-medium text-red-700 hover:bg-red-100"
          >
            Retry
          </button>
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm space-y-3 text-sm">
          <h2 className="text-base font-semibold text-slate-900">Student & Guardian Info</h2>
          <div>
            <span className="text-slate-500">Phone:</span>{" "}
            <span className="font-medium text-slate-900">{customer.phone}</span>
          </div>
          <div>
            <span className="text-slate-500">Guardian Name:</span>{" "}
            <span className="text-slate-900">{customer.guardian_name ?? "—"}</span>
          </div>
          <div>
            <span className="text-slate-500">Guardian Phone:</span>{" "}
            <span className="text-slate-900">{customer.guardian_phone ?? "—"}</span>
          </div>
          <div>
            <span className="text-slate-500">Notes:</span>{" "}
            <span className="text-slate-900">{customer.notes ?? "—"}</span>
          </div>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-sm space-y-4 text-sm">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-base font-semibold text-slate-900">Current Subscription</h2>
            {activeSub ? (
              <div className="flex flex-wrap gap-2">
                {paymentSummary &&
                  paymentSummary.subscription_id === activeSub.id &&
                  paymentSummary.can_record_payment && (
                    <button
                      type="button"
                      onClick={() =>
                        setPaymentDrawerSub({
                          id: activeSub.id,
                          planName: activeSub.plan_name,
                          agreedPrice: paymentSummary.agreed_price,
                          paidThisMonth: paymentSummary.paid_this_month,
                          pendingBalance: paymentSummary.pending_balance,
                        })
                      }
                      className="rounded-md bg-slate-900 px-2.5 py-1 text-xs font-medium text-white hover:bg-slate-800"
                    >
                      Record Payment
                    </button>
                  )}
                <button
                  type="button"
                  onClick={() => setAssignModalMode("edit")}
                  className="rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                >
                  Edit Price
                </button>
                <button
                  type="button"
                  onClick={() => setCancelModalOpen(true)}
                  className="rounded-md border border-red-200 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50"
                >
                  Cancel Plan
                </button>
              </div>
            ) : customer.status === "active" ? (
              <button
                type="button"
                onClick={() => setAssignModalMode("create")}
                className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
              >
                Assign Plan
              </button>
            ) : null}
          </div>

          {activeSub ? (
            <div className="space-y-2">
              <div>
                <span className="text-slate-500">Plan:</span>{" "}
                <span className="font-medium text-slate-900">{activeSub.plan_name}</span>
              </div>
              <div>
                <span className="text-slate-500">Agreed Monthly Fee:</span>{" "}
                <span className="font-medium text-slate-900">
                  {formatCurrency(activeSub.agreed_price, currency)}
                </span>
              </div>
              {activeSub.discount_note && (
                <div>
                  <span className="text-slate-500">Discount Note:</span>{" "}
                  <span className="text-slate-900">{activeSub.discount_note}</span>
                </div>
              )}
              {paymentSummary && paymentSummary.subscription_id === activeSub.id && (
                <div className="mt-3 space-y-2">
                  <div className="flex items-center justify-between text-sm">
                    <span className="text-slate-600">Current Month Status:</span>
                    <span
                      className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${feeStatusBadgeClass(
                        paymentSummary.fee_status,
                      )}`}
                    >
                      {feeStatusLabel(paymentSummary.fee_status)}
                    </span>
                  </div>
                  <FeeSummaryCard
                    currency={currency}
                    agreedPrice={paymentSummary.agreed_price}
                    paidThisMonth={paymentSummary.paid_this_month}
                    pendingBalance={paymentSummary.pending_balance}
                    className="p-3 space-y-1"
                  />
                </div>
              )}
            </div>
          ) : hasSettleableExitBalance && latestSub && paymentSummary ? (
            <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 space-y-2 text-amber-900">
              <div className="font-medium">Unpaid Current-Month Exit Balance</div>
              <div>
                Cancelled plan <strong>{latestSub.plan_name}</strong> still has{" "}
                <strong>{formatCurrency(paymentSummary.pending_balance, currency)}</strong> remaining
                for this month.
              </div>
              <button
                type="button"
                onClick={() =>
                  setPaymentDrawerSub({
                    id: latestSub.id,
                    planName: latestSub.plan_name,
                    agreedPrice: paymentSummary.agreed_price,
                    paidThisMonth: paymentSummary.paid_this_month,
                    pendingBalance: paymentSummary.pending_balance,
                  })
                }
                className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
              >
                Settle Exit Balance
              </button>
            </div>
          ) : customer.status === "active" ? (
            <p className="text-slate-600">
              No active subscription assigned yet. Click Assign Plan to enroll this student.
            </p>
          ) : (
            <p className="text-slate-600">
              Student is inactive. Reactivate this student before assigning a new plan.
            </p>
          )}
        </div>
      </div>

      <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
          <h2 className="text-base font-semibold text-slate-900">
            Payment History {focusSub ? `(${focusSub.plan_name})` : ""}
          </h2>
          {canSettleSelectedCancelledSub && focusSub && paymentSummary && (
            <button
              type="button"
              onClick={() =>
                setPaymentDrawerSub({
                  id: focusSub.id,
                  planName: focusSub.plan_name,
                  agreedPrice: paymentSummary.agreed_price,
                  paidThisMonth: paymentSummary.paid_this_month,
                  pendingBalance: paymentSummary.pending_balance,
                })
              }
              className="rounded-md bg-slate-900 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-800"
            >
              Settle Exit Balance ({formatCurrency(paymentSummary.pending_balance, currency)})
            </button>
          )}
        </div>
        {ledgerError ? (
          <div role="alert" className="p-6 text-sm text-red-700 bg-red-50">
            {ledgerError}
          </div>
        ) : !paymentSummary || paymentSummary.payments.length === 0 ? (
          <div className="p-6 text-sm text-slate-500">No payments recorded yet.</div>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-4 py-3 font-medium">Paid Date</th>
                <th className="px-4 py-3 font-medium">Billing Period</th>
                <th className="px-4 py-3 font-medium">Amount</th>
                <th className="px-4 py-3 font-medium">Method</th>
                <th className="px-4 py-3 font-medium">Source</th>
                <th className="px-4 py-3 font-medium">Note</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {paymentSummary.payments.map((p) => (
                <tr key={p.id}>
                  <td className="px-4 py-3 text-slate-700">{formatDate(p.paid_at)}</td>
                  <td className="px-4 py-3 text-slate-600">{p.billing_period}</td>
                  <td className="px-4 py-3 font-medium text-slate-900">
                    {formatCurrency(p.amount, currency)}
                  </td>
                  <td className="px-4 py-3 text-slate-600">{p.payment_method}</td>
                  <td className="px-4 py-3 text-slate-600">{p.source}</td>
                  <td className="px-4 py-3 text-slate-600">{p.note ?? "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="rounded-xl border border-slate-200 bg-white shadow-sm overflow-hidden">
        <div className="border-b border-slate-200 px-6 py-4">
          <h2 className="text-base font-semibold text-slate-900">Subscription History</h2>
        </div>
        {subscriptions.length === 0 ? (
          <div className="p-6 text-sm text-slate-500">No subscription history yet.</div>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-4 py-3 font-medium">Plan</th>
                <th className="px-4 py-3 font-medium">Agreed Fee</th>
                <th className="px-4 py-3 font-medium">Discount Note</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="px-4 py-3 font-medium">Dates</th>
                <th className="px-4 py-3 font-medium">Cancellation Reason</th>
                <th className="px-4 py-3 font-medium text-right">Ledger</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {subscriptions.map((sub) => {
                const isSelected = focusSub?.id === sub.id;
                return (
                  <tr key={sub.id} className={isSelected ? "bg-slate-50/70" : undefined}>
                    <td className="px-4 py-3 font-medium text-slate-900">{sub.plan_name}</td>
                    <td className="px-4 py-3 text-slate-700">
                      {formatCurrency(sub.agreed_price, currency)}
                    </td>
                    <td className="px-4 py-3 text-slate-600">{sub.discount_note ?? "—"}</td>
                    <td className="px-4 py-3">
                      <span
                        className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${
                          sub.status === "active"
                            ? "bg-emerald-50 text-emerald-700"
                            : "bg-slate-100 text-slate-600"
                        }`}
                      >
                        {sub.status}
                      </span>
                    </td>
                    <td className="px-4 py-3 text-slate-600">
                      <div>Started {formatDate(sub.started_at)}</div>
                      {sub.cancelled_at && (
                        <div className="text-xs text-slate-500">
                          Ended {formatDate(sub.cancelled_at)}
                        </div>
                      )}
                    </td>
                    <td className="px-4 py-3 text-slate-600">
                      {sub.cancellation_reason ?? "—"}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <button
                        type="button"
                        onClick={() => handleSelectLedgerSubscription(sub.id)}
                        className={`rounded-md border px-2.5 py-1 text-xs font-medium ${
                          isSelected
                            ? "border-slate-900 bg-slate-900 text-white"
                            : "border-slate-300 text-slate-700 hover:bg-slate-100"
                        }`}
                      >
                        {isSelected ? "Viewing" : "View Ledger"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {assignModalMode && (
        <AssignPlanModal
          customerId={customer.id}
          customerName={customer.full_name}
          existingSubscription={assignModalMode === "edit" ? activeSub : null}
          onClose={() => setAssignModalMode(null)}
          onSaved={() => {
            setAssignModalMode(null);
            loadCustomer();
          }}
        />
      )}

      {cancelModalOpen && activeSub && (
        <CancelSubscriptionModal
          subscriptionId={activeSub.id}
          planName={activeSub.plan_name}
          studentName={customer.full_name}
          onClose={() => setCancelModalOpen(false)}
          onCancelled={() => {
            setCancelModalOpen(false);
            loadCustomer();
          }}
        />
      )}

      {paymentDrawerSub && (
        <RecordPaymentDrawer
          subscriptionId={paymentDrawerSub.id}
          studentName={customer.full_name}
          planName={paymentDrawerSub.planName}
          agreedPrice={paymentDrawerSub.agreedPrice}
          paidThisMonth={paymentDrawerSub.paidThisMonth}
          pendingBalance={paymentDrawerSub.pendingBalance}
          onClose={() => setPaymentDrawerSub(null)}
          onRecorded={() => {
            setPaymentDrawerSub(null);
            loadCustomer();
          }}
        />
      )}
    </div>
  );
}
