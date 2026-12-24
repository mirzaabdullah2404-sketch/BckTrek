import { useEffect, useState, type FormEvent } from "react";

import { ApiError, apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { validateMoneyInput } from "../../lib/money";
import type { ActiveSubscriptionSummary } from "../customers/types";
import type { Plan } from "../plans/PlansPage";
import type { Subscription } from "./types";

interface Props {
  customerId: string;
  customerName: string;
  existingSubscription?: ActiveSubscriptionSummary | null;
  onClose: () => void;
  onSaved: () => void;
}

export function AssignPlanModal({
  customerId,
  customerName,
  existingSubscription = null,
  onClose,
  onSaved,
}: Props) {
  const { workspace } = useAuth();
  const currency = workspace?.currency ?? "PKR";
  const isEditing = Boolean(existingSubscription);

  const [plans, setPlans] = useState<Plan[]>([]);
  const [loadingPlans, setLoadingPlans] = useState(!isEditing);
  const [planId, setPlanId] = useState(existingSubscription?.plan_id ?? "");
  const [agreedPrice, setAgreedPrice] = useState(existingSubscription?.agreed_price ?? "");
  const [discountNote, setDiscountNote] = useState(existingSubscription?.discount_note ?? "");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (isEditing) return;
    const controller = new AbortController();
    setLoadingPlans(true);
    setError(null);
    apiRequest<Plan[]>("/api/v1/plans?include_archived=false", {
      signal: controller.signal,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        setPlans(data);
        if (data.length > 0) {
          setPlanId(data[0].id);
          setAgreedPrice(data[0].default_price);
        }
      })
      .catch((err) => {
        if (controller.signal.aborted || (err instanceof DOMException && err.name === "AbortError")) {
          return;
        }
        setError(err instanceof ApiError ? err.message : "Failed to load active plans.");
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingPlans(false);
        }
      });

    return () => controller.abort();
  }, [isEditing]);

  function handlePlanSelect(nextPlanId: string) {
    setPlanId(nextPlanId);
    const selected = plans.find((p) => p.id === nextPlanId);
    if (selected) {
      setAgreedPrice(selected.default_price);
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);

    if (!isEditing && !planId) {
      setError("Please select a plan.");
      return;
    }
    const { value: normalizedPrice, error: priceError } = validateMoneyInput(
      agreedPrice,
      "Agreed price",
    );
    if (priceError || !normalizedPrice) {
      setError(priceError ?? "Invalid agreed price.");
      return;
    }

    setSaving(true);
    try {
      if (existingSubscription) {
        await apiRequest<Subscription>(`/api/v1/subscriptions/${existingSubscription.id}`, {
          method: "PATCH",
          body: JSON.stringify({
            agreed_price: normalizedPrice,
            discount_note: discountNote.trim() || null,
          }),
        });
      } else {
        await apiRequest<Subscription>("/api/v1/subscriptions", {
          method: "POST",
          body: JSON.stringify({
            customer_id: customerId,
            plan_id: planId,
            agreed_price: normalizedPrice,
            discount_note: discountNote.trim() || null,
          }),
        });
      }
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save subscription.");
    } finally {
      setSaving(false);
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
          {isEditing ? `Edit Pricing — ${customerName}` : `Assign Plan — ${customerName}`}
        </h2>

        {error && (
          <div
            role="alert"
            className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
          >
            {error}
          </div>
        )}

        {loadingPlans ? (
          <div className="py-6 text-center text-sm text-slate-500">Loading active plans...</div>
        ) : !isEditing && error && plans.length === 0 ? (
          <div className="mt-4 flex justify-end">
            <button
              type="button"
              onClick={onClose}
              className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-100"
            >
              Close
            </button>
          </div>
        ) : !isEditing && plans.length === 0 ? (
          <div className="mt-4 space-y-4">
            <p className="text-sm text-slate-600">
              No active plans available. Create an active plan first before enrolling this student.
            </p>
            <div className="flex justify-end">
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-100"
              >
                Close
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={handleSubmit} className="mt-4 space-y-4">
            {isEditing ? (
              <div>
                <span className="block text-sm font-medium text-slate-700">Plan</span>
                <p className="mt-1 text-sm font-medium text-slate-900">
                  {existingSubscription?.plan_name}
                </p>
              </div>
            ) : (
              <div>
                <label htmlFor="sub_plan" className="block text-sm font-medium text-slate-700">
                  Plan
                </label>
                <select
                  id="sub_plan"
                  value={planId}
                  onChange={(e) => handlePlanSelect(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                >
                  {plans.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name} ({currency} {p.default_price})
                    </option>
                  ))}
                </select>
              </div>
            )}

            <div>
              <label htmlFor="sub_price" className="block text-sm font-medium text-slate-700">
                Agreed Monthly Fee ({currency})
              </label>
              <input
                id="sub_price"
                type="text"
                inputMode="decimal"
                autoFocus
                required
                value={agreedPrice}
                onChange={(e) => setAgreedPrice(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
              />
              <p className="mt-1 text-xs text-slate-500">
                Pre-filled from plan default; edit to apply sibling or custom pricing.
              </p>
            </div>

            <div>
              <label htmlFor="sub_note" className="block text-sm font-medium text-slate-700">
                Discount / Pricing Note (optional)
              </label>
              <input
                id="sub_note"
                type="text"
                maxLength={500}
                value={discountNote}
                onChange={(e) => setDiscountNote(e.target.value)}
                className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                placeholder="e.g. Sibling discount"
              />
            </div>

            <div className="flex justify-end gap-3 pt-2">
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
                disabled={saving}
                className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
              >
                {saving ? "Saving..." : isEditing ? "Save Pricing" : "Assign Plan"}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  );
}
