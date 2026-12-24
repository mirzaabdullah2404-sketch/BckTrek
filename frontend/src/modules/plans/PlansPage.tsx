import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";

import { ApiError, apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { validateMoneyInput } from "../../lib/money";
import { AssignPlanModal } from "../subscriptions/AssignPlanModal";

export interface Plan {
  id: string;
  tenant_id: string;
  name: string;
  default_price: string;
  billing_cycle_days: number;
  is_active: boolean;
  created_at: string;
}

export function PlansPage() {
  const { workspace } = useAuth();
  const currency = workspace?.currency ?? "PKR";

  const [plans, setPlans] = useState<Plan[]>([]);
  const [includeArchived, setIncludeArchived] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [modalOpen, setModalOpen] = useState(false);
  const [editingPlan, setEditingPlan] = useState<Plan | null>(null);
  const [name, setName] = useState("");
  const [defaultPrice, setDefaultPrice] = useState("");
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [togglingIds, setTogglingIds] = useState<Set<string>>(() => new Set());
  const [assignPlanTarget, setAssignPlanTarget] = useState<Plan | null>(null);

  const requestIdRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  const fetchPlans = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const reqId = ++requestIdRef.current;

    setLoading(true);
    setError(null);
    try {
      const data = await apiRequest<Plan[]>(
        `/api/v1/plans?include_archived=${includeArchived ? "true" : "false"}`,
        { signal: controller.signal },
      );
      if (reqId === requestIdRef.current) {
        setPlans(data);
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      if (reqId === requestIdRef.current) {
        setError(err instanceof ApiError ? err.message : "Failed to load plans.");
      }
    } finally {
      if (reqId === requestIdRef.current) {
        setLoading(false);
      }
    }
  }, [includeArchived]);

  useEffect(() => {
    fetchPlans();
    return () => abortRef.current?.abort();
  }, [fetchPlans]);

  function openCreateModal() {
    setEditingPlan(null);
    setName("");
    setDefaultPrice("");
    setFormError(null);
    setModalOpen(true);
  }

  function openEditModal(plan: Plan) {
    setEditingPlan(plan);
    setName(plan.name);
    setDefaultPrice(plan.default_price);
    setFormError(null);
    setModalOpen(true);
  }

  async function handleSave(e: FormEvent) {
    e.preventDefault();
    setFormError(null);

    const trimmedName = name.trim();
    if (!trimmedName || trimmedName.length > 120) {
      setFormError("Plan name must be between 1 and 120 characters.");
      return;
    }

    const { value: normalizedPrice, error: priceError } = validateMoneyInput(
      defaultPrice,
      "Default price",
    );
    if (priceError || !normalizedPrice) {
      setFormError(priceError ?? "Invalid price.");
      return;
    }

    setSaving(true);
    try {
      if (editingPlan) {
        await apiRequest<Plan>(`/api/v1/plans/${editingPlan.id}`, {
          method: "PATCH",
          body: JSON.stringify({
            name: trimmedName,
            default_price: normalizedPrice,
          }),
        });
      } else {
        await apiRequest<Plan>("/api/v1/plans", {
          method: "POST",
          body: JSON.stringify({
            name: trimmedName,
            default_price: normalizedPrice,
          }),
        });
      }
      setModalOpen(false);
      await fetchPlans();
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Failed to save plan.");
    } finally {
      setSaving(false);
    }
  }

  async function handleToggleArchive(plan: Plan) {
    setTogglingIds((prev) => new Set(prev).add(plan.id));
    setError(null);
    try {
      await apiRequest<Plan>(`/api/v1/plans/${plan.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: !plan.is_active }),
      });
      await fetchPlans();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update plan status.");
    } finally {
      setTogglingIds((prev) => {
        const next = new Set(prev);
        next.delete(plan.id);
        return next;
      });
    }
  }

  return (
    <div>
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Fee Plans</h1>
          <p className="mt-1 text-sm text-slate-600">
            Reusable monthly fee templates. Archived plans stay hidden from new enrollments.
          </p>
        </div>

        <div className="flex items-center gap-3">
          <label className="inline-flex items-center gap-2 text-sm text-slate-700 cursor-pointer">
            <input
              type="checkbox"
              checked={includeArchived}
              onChange={(e) => setIncludeArchived(e.target.checked)}
              className="rounded border-slate-300"
            />
            Show archived
          </label>
          <button
            type="button"
            onClick={openCreateModal}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
          >
            New Plan
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="mt-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
        >
          {error}
        </div>
      )}

      <div className="mt-6 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        {loading ? (
          <div className="p-8 text-center text-sm text-slate-500">Loading plans...</div>
        ) : plans.length === 0 ? (
          <div className="p-8 text-center">
            <p className="text-sm text-slate-600">
              {includeArchived
                ? "No plans created yet."
                : "No active plans yet. Create your first monthly fee plan."}
            </p>
            <button
              type="button"
              onClick={openCreateModal}
              className="mt-4 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
            >
              Create Plan
            </button>
          </div>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-4 py-3 font-medium">Plan Name</th>
                <th className="px-4 py-3 font-medium">Default Monthly Fee</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="px-4 py-3 font-medium text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {plans.map((plan) => {
                const isToggling = togglingIds.has(plan.id);
                return (
                  <tr key={plan.id} className="hover:bg-slate-50">
                    <td className="px-4 py-3 font-medium text-slate-900">{plan.name}</td>
                    <td className="px-4 py-3 text-slate-700">
                      {currency} {plan.default_price}
                    </td>
                    <td className="px-4 py-3">
                      {plan.is_active ? (
                        <span className="inline-flex items-center rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-700">
                          Active
                        </span>
                      ) : (
                        <span className="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-600">
                          Archived
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right space-x-2">
                      {plan.is_active && (
                        <button
                          type="button"
                          disabled={isToggling}
                          onClick={() => setAssignPlanTarget(plan)}
                          className="rounded-md bg-slate-900 px-2.5 py-1 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                        >
                          Assign to Student
                        </button>
                      )}
                      <button
                        type="button"
                        disabled={isToggling}
                        onClick={() => openEditModal(plan)}
                        className="rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        disabled={isToggling}
                        onClick={() => handleToggleArchive(plan)}
                        className="rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                      >
                        {isToggling
                          ? "Updating..."
                          : plan.is_active
                            ? "Archive"
                            : "Restore"}
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {modalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 px-4"
        >
          <div className="w-full max-w-md rounded-xl bg-white p-6 shadow-lg">
            <h2 className="text-lg font-semibold text-slate-900">
              {editingPlan ? "Edit Plan" : "Create Plan"}
            </h2>
            {editingPlan && (
              <p className="mt-1 text-xs text-slate-500">
                Updating default price only affects new enrollments; existing students keep their
                agreed price.
              </p>
            )}

            {formError && (
              <div
                role="alert"
                className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
              >
                {formError}
              </div>
            )}

            <form onSubmit={handleSave} className="mt-4 space-y-4">
              <div>
                <label htmlFor="plan_name" className="block text-sm font-medium text-slate-700">
                  Plan Name
                </label>
                <input
                  id="plan_name"
                  type="text"
                  required
                  maxLength={120}
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                  placeholder="e.g. O-Level Full Package"
                />
              </div>

              <div>
                <label htmlFor="plan_price" className="block text-sm font-medium text-slate-700">
                  Default Monthly Fee ({currency})
                </label>
                <input
                  id="plan_price"
                  type="number"
                  required
                  min="0"
                  max="9999999999.99"
                  step="0.01"
                  value={defaultPrice}
                  onChange={(e) => setDefaultPrice(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                  placeholder="5000.00"
                />
              </div>

              <div className="flex justify-end gap-3 pt-2">
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => setModalOpen(false)}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-100"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={saving}
                  className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  {saving ? "Saving..." : "Save Plan"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {assignPlanTarget && (
        <AssignPlanModal
          initialPlan={assignPlanTarget}
          onClose={() => setAssignPlanTarget(null)}
          onSaved={() => {
            setAssignPlanTarget(null);
          }}
        />
      )}
    </div>
  );
}
