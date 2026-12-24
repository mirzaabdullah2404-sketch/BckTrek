import { useEffect, useRef, useState, type FormEvent } from "react";

import { ApiError, apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { compareMoney, formatCurrency, validateMoneyInput } from "../../lib/money";
import { FeeSummaryCard } from "./FeeSummaryCard";
import type { PaymentMethod, PaymentRecordResult } from "./types";

interface Props {
  subscriptionId: string;
  studentName: string;
  planName: string;
  agreedPrice: string;
  paidThisMonth: string;
  pendingBalance: string;
  onClose: () => void;
  onRecorded: () => void;
}

function createIdempotencyKey(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return `web-${crypto.randomUUID()}`;
  }
  return `web-${Date.now()}-${Math.random().toString(36).slice(2, 12)}`;
}

export function RecordPaymentDrawer({
  subscriptionId,
  studentName,
  planName,
  agreedPrice,
  paidThisMonth,
  pendingBalance,
  onClose,
  onRecorded,
}: Props) {
  const { workspace } = useAuth();
  const currency = workspace?.currency ?? "PKR";

  const [idempotencyKey, setIdempotencyKey] = useState(createIdempotencyKey);
  const hadErrorRef = useRef(false);
  const [amount, setAmount] = useState(pendingBalance);
  const [paymentMethod, setPaymentMethod] = useState<PaymentMethod>("cash");
  const [note, setNote] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setIdempotencyKey(createIdempotencyKey());
    hadErrorRef.current = false;
    setAmount(pendingBalance);
    setPaymentMethod("cash");
    setNote("");
    setError(null);
  }, [subscriptionId, pendingBalance]);

  useEffect(() => {
    function handleKeyDown(e: KeyboardEvent) {
      if (e.key === "Escape" && !saving) {
        onClose();
      }
    }
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [saving, onClose]);

  function refreshKeyAfterErrorIfEdited() {
    if (hadErrorRef.current) {
      hadErrorRef.current = false;
      setIdempotencyKey(createIdempotencyKey());
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (saving) return;
    setError(null);

    const { value: normalizedAmount, error: amountError } = validateMoneyInput(amount, "Amount", {
      allowZero: false,
    });
    if (amountError || !normalizedAmount) {
      setError(amountError ?? "Invalid payment amount.");
      return;
    }
    if (compareMoney(normalizedAmount, pendingBalance) > 0) {
      setError(
        `Payment amount cannot exceed remaining balance (${formatCurrency(pendingBalance, currency)}).`,
      );
      return;
    }

    setSaving(true);
    try {
      await apiRequest<PaymentRecordResult>("/api/v1/payments", {
        method: "POST",
        body: JSON.stringify({
          subscription_id: subscriptionId,
          amount: normalizedAmount,
          payment_method: paymentMethod,
          note: note.trim() || null,
          idempotency_key: idempotencyKey,
        }),
      });
      onRecorded();
    } catch (err) {
      hadErrorRef.current = true;
      setError(err instanceof ApiError ? err.message : "Failed to record payment.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/40"
    >
      <div className="h-full w-full max-w-md overflow-y-auto bg-white p-6 shadow-xl flex flex-col justify-between">
        <div>
          <div className="flex items-start justify-between">
            <div>
              <h2 className="text-lg font-semibold text-slate-900">Record Payment</h2>
              <p className="mt-0.5 text-sm text-slate-600">
                {studentName} — {planName}
              </p>
            </div>
            <button
              type="button"
              disabled={saving}
              onClick={onClose}
              className="rounded-md px-2 py-1 text-sm text-slate-500 hover:bg-slate-100"
            >
              Close
            </button>
          </div>

          <FeeSummaryCard
            currency={currency}
            agreedPrice={agreedPrice}
            paidThisMonth={paidThisMonth}
            pendingBalance={pendingBalance}
            className="mt-4"
          />

          {error && (
            <div
              role="alert"
              className="mt-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
            >
              {error}
            </div>
          )}

          <form
            id="record-payment-form"
            noValidate
            onSubmit={handleSubmit}
            className="mt-5 space-y-4"
          >
            <div>
              <label htmlFor="pay_amount" className="block text-sm font-medium text-slate-700">
                Payment Amount ({currency})
              </label>
              <input
                id="pay_amount"
                type="text"
                inputMode="decimal"
                autoFocus
                required
                value={amount}
                onChange={(e) => {
                  refreshKeyAfterErrorIfEdited();
                  setAmount(e.target.value);
                }}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
              />
              <p className="mt-1 text-xs text-slate-500">
                Enter full remaining balance or a partial cash installment.
              </p>
            </div>

            <div>
              <label htmlFor="pay_method" className="block text-sm font-medium text-slate-700">
                Payment Method
              </label>
              <select
                id="pay_method"
                value={paymentMethod}
                onChange={(e) => {
                  refreshKeyAfterErrorIfEdited();
                  setPaymentMethod(e.target.value as PaymentMethod);
                }}
                className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
              >
                <option value="cash">Cash</option>
                <option value="bank_transfer">Bank Transfer</option>
                <option value="other">Other</option>
              </select>
            </div>

            <div>
              <label htmlFor="pay_note" className="block text-sm font-medium text-slate-700">
                Note (optional)
              </label>
              <input
                id="pay_note"
                type="text"
                maxLength={1000}
                value={note}
                onChange={(e) => {
                  refreshKeyAfterErrorIfEdited();
                  setNote(e.target.value);
                }}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                placeholder="e.g. Partial cash received at desk"
              />
            </div>
          </form>
        </div>

        <div className="mt-6 flex justify-end gap-3 border-t border-slate-200 pt-4">
          <button
            type="button"
            disabled={saving}
            onClick={onClose}
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-100"
          >
            Cancel
          </button>
          <button
            type="submit"
            form="record-payment-form"
            disabled={saving}
            className="rounded-lg bg-slate-900 px-5 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {saving ? "Saving..." : "Save Payment"}
          </button>
        </div>
      </div>
    </div>
  );
}
