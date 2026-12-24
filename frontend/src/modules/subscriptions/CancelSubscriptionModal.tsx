import { useEffect, useState, type FormEvent } from "react";

import { ApiError, apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { FeeSummaryCard } from "../payments/FeeSummaryCard";
import type { ExitSummary, Subscription } from "./types";

interface Props {
  subscriptionId: string;
  planName: string;
  studentName: string;
  onClose: () => void;
  onCancelled: () => void;
}

export function CancelSubscriptionModal({
  subscriptionId,
  planName,
  studentName,
  onClose,
  onCancelled,
}: Props) {
  const { workspace } = useAuth();
  const currency = workspace?.currency ?? "PKR";

  const [summary, setSummary] = useState<ExitSummary | null>(null);
  const [loadingSummary, setLoadingSummary] = useState(true);
  const [reason, setReason] = useState("");
  const [cancelling, setCancelling] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    setLoadingSummary(true);
    setError(null);
    apiRequest<ExitSummary>(`/api/v1/subscriptions/${subscriptionId}/exit-summary`, {
      signal: controller.signal,
    })
      .then((data) => {
        if (!controller.signal.aborted) {
          setSummary(data);
        }
      })
      .catch((err) => {
        if (controller.signal.aborted || (err instanceof DOMException && err.name === "AbortError")) {
          return;
        }
        setError(err instanceof ApiError ? err.message : "Failed to load exit balance.");
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingSummary(false);
        }
      });

    return () => controller.abort();
  }, [subscriptionId]);

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape" && !cancelling) {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [cancelling, onClose]);

  async function handleConfirm(e: FormEvent) {
    e.preventDefault();
    setCancelling(true);
    setError(null);
    try {
      await apiRequest<Subscription>(`/api/v1/subscriptions/${subscriptionId}/cancel`, {
        method: "POST",
        body: JSON.stringify({
          cancellation_reason: reason.trim() || null,
        }),
      });
      onCancelled();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to cancel subscription.");
    } finally {
      setCancelling(false);
    }
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 px-4"
    >
      <div className="w-full max-w-md rounded-xl bg-white p-6 shadow-lg">
        <h2 className="text-lg font-semibold text-slate-900">
          Cancel {planName} for {studentName}?
        </h2>

        {loadingSummary ? (
          <div className="py-4 text-sm text-slate-500">Checking current month balance...</div>
        ) : summary ? (
          <FeeSummaryCard
            currency={currency}
            agreedPrice={summary.agreed_price}
            paidThisMonth={summary.paid_this_month}
            pendingBalance={summary.pending_balance}
            balanceLabel="Exit Pending Balance"
            feeStatus={summary.fee_status}
            className="mt-3 p-3 space-y-1"
          />
        ) : null}

        {error && (
          <div
            role="alert"
            className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
          >
            {error}
          </div>
        )}

        <form onSubmit={handleConfirm} className="mt-4 space-y-4">
          <div>
            <label htmlFor="cancel_reason" className="block text-sm font-medium text-slate-700">
              Cancellation Reason (optional)
            </label>
            <input
              id="cancel_reason"
              type="text"
              maxLength={500}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
              placeholder="e.g. Switching package, completed term"
            />
          </div>

          <div className="flex justify-end gap-3 pt-2">
            <button
              type="button"
              disabled={cancelling}
              onClick={onClose}
              className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-100"
            >
              Keep Plan
            </button>
            <button
              type="submit"
              disabled={cancelling || loadingSummary}
              className="rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-50"
            >
              {cancelling ? "Cancelling..." : "Confirm Cancel"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
