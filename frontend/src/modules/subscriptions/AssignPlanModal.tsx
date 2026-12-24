import { useEffect, useState, type FormEvent } from "react";

import { ApiError, apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { validateMoneyInput } from "../../lib/money";
import type { ActiveSubscriptionSummary, Customer } from "../customers/types";
import type { Plan } from "../plans/PlansPage";
import type { Subscription } from "./types";

interface Props {
  customerId?: string;
  customerName?: string;
  initialPlan?: Plan | null;
  existingSubscription?: ActiveSubscriptionSummary | null;
  onClose: () => void;
  onSaved: () => void;
}

export function AssignPlanModal({
  customerId,
  customerName,
  initialPlan = null,
  existingSubscription = null,
  onClose,
  onSaved,
}: Props) {
  const { workspace } = useAuth();
  const currency = workspace?.currency ?? "PKR";
  const isEditing = Boolean(existingSubscription);
  const isPlanFirstMode = Boolean(initialPlan && !customerId && !isEditing);

  const [sourceTab, setSourceTab] = useState<"stored" | "custom">("stored");
  const [plans, setPlans] = useState<Plan[]>([]);
  const [loadingPlans, setLoadingPlans] = useState(!isEditing && !isPlanFirstMode);
  const [planId, setPlanId] = useState(existingSubscription?.plan_id ?? initialPlan?.id ?? "");
  const [agreedPrice, setAgreedPrice] = useState(
    existingSubscription?.agreed_price ?? initialPlan?.default_price ?? "",
  );
  const [discountNote, setDiscountNote] = useState(existingSubscription?.discount_note ?? "");

  // Custom plan creation fields
  const [customPlanName, setCustomPlanName] = useState("");
  const [customPlanPrice, setCustomPlanPrice] = useState("");
  const [customAgreedPrice, setCustomAgreedPrice] = useState("");
  const [customAgreedTouched, setCustomAgreedTouched] = useState(false);

  // Plan-first student picker fields (when invoked from Fee Plans page)
  const [eligibleStudents, setEligibleStudents] = useState<Customer[]>([]);
  const [loadingStudents, setLoadingStudents] = useState(isPlanFirstMode);
  const [selectedStudentId, setSelectedStudentId] = useState("");

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (isEditing || isPlanFirstMode) return;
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
        setError(err instanceof ApiError ? err.message : "Failed to load stored plans.");
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingPlans(false);
        }
      });

    return () => controller.abort();
  }, [isEditing, isPlanFirstMode]);

  useEffect(() => {
    if (!isPlanFirstMode) return;
    const controller = new AbortController();
    setLoadingStudents(true);
    setError(null);
    apiRequest<Customer[]>("/api/v1/customers?status=active", {
      signal: controller.signal,
    })
      .then((data) => {
        if (controller.signal.aborted) return;
        const unenrolled = data.filter((c) => !c.active_subscription);
        setEligibleStudents(unenrolled);
        if (unenrolled.length > 0) {
          setSelectedStudentId(unenrolled[0].id);
        }
      })
      .catch((err) => {
        if (controller.signal.aborted || (err instanceof DOMException && err.name === "AbortError")) {
          return;
        }
        setError(err instanceof ApiError ? err.message : "Failed to load students.");
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          setLoadingStudents(false);
        }
      });

    return () => controller.abort();
  }, [isPlanFirstMode]);

  function handlePlanSelect(nextPlan: Plan) {
    setPlanId(nextPlan.id);
    setAgreedPrice(nextPlan.default_price);
  }

  function handleCustomPlanPriceChange(value: string) {
    setCustomPlanPrice(value);
    if (!customAgreedTouched) {
      setCustomAgreedPrice(value);
    }
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);

    const targetCustomerId = isPlanFirstMode ? selectedStudentId : customerId;
    if (!isEditing && !targetCustomerId) {
      setError("Please select a student.");
      return;
    }

    if (isEditing && existingSubscription) {
      const { value: normalizedPrice, error: priceError } = validateMoneyInput(
        agreedPrice,
        "Agreed monthly fee",
      );
      if (priceError || !normalizedPrice) {
        setError(priceError ?? "Invalid agreed price.");
        return;
      }

      setSaving(true);
      try {
        await apiRequest<Subscription>(`/api/v1/subscriptions/${existingSubscription.id}`, {
          method: "PATCH",
          body: JSON.stringify({
            agreed_price: normalizedPrice,
            discount_note: discountNote.trim() || null,
          }),
        });
        onSaved();
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Failed to update pricing.");
      } finally {
        setSaving(false);
      }
      return;
    }

    if (sourceTab === "custom" && !isPlanFirstMode) {
      const trimmedPlanName = customPlanName.trim();
      if (!trimmedPlanName || trimmedPlanName.length > 120) {
        setError("Plan name must be between 1 and 120 characters.");
        return;
      }
      const { value: normalizedDefaultPrice, error: defaultPriceErr } = validateMoneyInput(
        customPlanPrice,
        "Plan monthly fee",
      );
      if (defaultPriceErr || !normalizedDefaultPrice) {
        setError(defaultPriceErr ?? "Invalid plan monthly fee.");
        return;
      }

      const agreedInput = customAgreedPrice.trim() || normalizedDefaultPrice;
      const { value: normalizedAgreed, error: agreedErr } = validateMoneyInput(
        agreedInput,
        "Student monthly fee",
      );
      if (agreedErr || !normalizedAgreed) {
        setError(agreedErr ?? "Invalid student monthly fee.");
        return;
      }

      setSaving(true);
      try {
        await apiRequest<Subscription>("/api/v1/subscriptions", {
          method: "POST",
          body: JSON.stringify({
            customer_id: targetCustomerId,
            custom_plan: {
              name: trimmedPlanName,
              default_price: normalizedDefaultPrice,
              billing_cycle_days: 30,
            },
            agreed_price: normalizedAgreed,
            discount_note: discountNote.trim() || null,
          }),
        });
        onSaved();
      } catch (err) {
        setError(err instanceof ApiError ? err.message : "Failed to create and assign plan.");
      } finally {
        setSaving(false);
      }
      return;
    }

    const activePlanId = isPlanFirstMode ? initialPlan?.id : planId;
    if (!activePlanId) {
      setError("Please select a stored plan.");
      return;
    }
    const { value: normalizedPrice, error: priceError } = validateMoneyInput(
      agreedPrice,
      "Agreed monthly fee",
    );
    if (priceError || !normalizedPrice) {
      setError(priceError ?? "Invalid agreed price.");
      return;
    }

    setSaving(true);
    try {
      await apiRequest<Subscription>("/api/v1/subscriptions", {
        method: "POST",
        body: JSON.stringify({
          customer_id: targetCustomerId,
          plan_id: activePlanId,
          agreed_price: normalizedPrice,
          discount_note: discountNote.trim() || null,
        }),
      });
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to assign plan.");
    } finally {
      setSaving(false);
    }
  }

  const title = isEditing
    ? `Edit Pricing — ${customerName ?? "Student"}`
    : isPlanFirstMode
      ? `Assign "${initialPlan?.name}" to Student`
      : `Build Plan — ${customerName ?? "Student"}`;

  const isLoading = loadingPlans || loadingStudents;

  return (
    <div
      role="dialog"
      aria-modal="true"
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 px-4"
    >
      <div className="w-full max-w-lg rounded-xl bg-white p-6 shadow-lg max-h-[90vh] overflow-y-auto">
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-semibold text-slate-900">{title}</h2>
            {!isEditing && !isPlanFirstMode && (
              <p className="mt-0.5 text-xs text-slate-500">
                Choose a stored plan or create a new plan for {customerName}.
              </p>
            )}
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-sm text-slate-400 hover:text-slate-700"
            aria-label="Close modal"
          >
            ✕
          </button>
        </div>

        {error && (
          <div
            role="alert"
            className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
          >
            {error}
          </div>
        )}

        {isLoading ? (
          <div className="py-8 text-center text-sm text-slate-500">
            {isPlanFirstMode ? "Loading students..." : "Loading stored plans..."}
          </div>
        ) : isPlanFirstMode && eligibleStudents.length === 0 ? (
          <div className="mt-4 space-y-4">
            <p className="text-sm text-slate-600">
              All active students already have a plan, or no active students exist yet. Add a new
              student on the Students page first.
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
          <div className="mt-4 space-y-4">
            {!isEditing && !isPlanFirstMode && (
              <div
                role="tablist"
                aria-label="Plan source"
                className="grid grid-cols-2 rounded-lg border border-slate-200 bg-slate-100 p-1"
              >
                <button
                  type="button"
                  role="tab"
                  aria-selected={sourceTab === "stored"}
                  onClick={() => {
                    setError(null);
                    setSourceTab("stored");
                  }}
                  className={`rounded-md px-3 py-1.5 text-sm font-medium transition ${
                    sourceTab === "stored"
                      ? "bg-white text-slate-900 shadow-sm"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  Stored Plans ({plans.length})
                </button>
                <button
                  type="button"
                  role="tab"
                  aria-selected={sourceTab === "custom"}
                  onClick={() => {
                    setError(null);
                    setSourceTab("custom");
                  }}
                  className={`rounded-md px-3 py-1.5 text-sm font-medium transition ${
                    sourceTab === "custom"
                      ? "bg-white text-slate-900 shadow-sm"
                      : "text-slate-600 hover:text-slate-900"
                  }`}
                >
                  Create Your Own Plan
                </button>
              </div>
            )}

            {!isEditing && !isPlanFirstMode && sourceTab === "stored" && plans.length === 0 ? (
              <div className="rounded-lg border border-dashed border-slate-300 bg-slate-50 p-5 text-center space-y-3">
                <p className="text-sm font-medium text-slate-800">No stored plans yet</p>
                <p className="text-xs text-slate-600">
                  Create your own custom fee plan now and assign it directly to {customerName}.
                </p>
                <div className="flex justify-center gap-2 pt-1">
                  <button
                    type="button"
                    onClick={() => {
                      setError(null);
                      setSourceTab("custom");
                    }}
                    className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
                  >
                    Create Your Own Plan
                  </button>
                  <button
                    type="button"
                    onClick={onClose}
                    className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm text-slate-700 hover:bg-slate-100"
                  >
                    Cancel
                  </button>
                </div>
              </div>
            ) : (
              <form onSubmit={handleSubmit} className="space-y-4">
                {isEditing ? (
                  <div>
                    <span className="block text-sm font-medium text-slate-700">Plan</span>
                    <p className="mt-1 text-sm font-medium text-slate-900">
                      {existingSubscription?.plan_name}
                    </p>
                  </div>
                ) : isPlanFirstMode ? (
                  <>
                    <div>
                      <span className="block text-sm font-medium text-slate-700">Selected Plan</span>
                      <p className="mt-1 text-sm font-medium text-slate-900">
                        {initialPlan?.name} ({currency} {initialPlan?.default_price}/month)
                      </p>
                    </div>
                    <div>
                      <label htmlFor="assign_student" className="block text-sm font-medium text-slate-700">
                        Student
                      </label>
                      <select
                        id="assign_student"
                        value={selectedStudentId}
                        onChange={(e) => setSelectedStudentId(e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                      >
                        {eligibleStudents.map((s) => (
                          <option key={s.id} value={s.id}>
                            {s.full_name} ({s.phone})
                          </option>
                        ))}
                      </select>
                    </div>
                  </>
                ) : sourceTab === "stored" ? (
                  <div>
                    <span className="block text-sm font-medium text-slate-700">
                      Stored Plans
                    </span>
                    <div className="mt-2 max-h-48 space-y-2 overflow-y-auto pr-1">
                      {plans.map((p) => {
                        const selected = p.id === planId;
                        return (
                          <button
                            key={p.id}
                            type="button"
                            onClick={() => handlePlanSelect(p)}
                            className={`flex w-full items-center justify-between rounded-lg border px-3 py-2.5 text-left text-sm transition ${
                              selected
                                ? "border-slate-900 bg-slate-50 ring-1 ring-slate-900"
                                : "border-slate-200 hover:border-slate-300 hover:bg-slate-50"
                            }`}
                          >
                            <div>
                              <div className="font-medium text-slate-900">{p.name}</div>
                              <div className="text-xs text-slate-500">
                                Monthly ({p.billing_cycle_days}-day cycle)
                              </div>
                            </div>
                            <div className="font-semibold text-slate-900">
                              {currency} {p.default_price}
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  </div>
                ) : (
                  <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-3.5">
                    <div>
                      <label htmlFor="custom_plan_name" className="block text-sm font-medium text-slate-700">
                        New Plan Name
                      </label>
                      <input
                        id="custom_plan_name"
                        type="text"
                        required
                        maxLength={120}
                        autoFocus
                        value={customPlanName}
                        onChange={(e) => setCustomPlanName(e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                        placeholder="e.g. Evening Tuition or Sibling Bundle"
                      />
                    </div>
                    <div>
                      <label htmlFor="custom_plan_price" className="block text-sm font-medium text-slate-700">
                        Default Monthly Fee ({currency})
                      </label>
                      <input
                        id="custom_plan_price"
                        type="text"
                        inputMode="decimal"
                        required
                        value={customPlanPrice}
                        onChange={(e) => handleCustomPlanPriceChange(e.target.value)}
                        className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                        placeholder="5000.00"
                      />
                      <p className="mt-1 text-xs text-slate-500">
                        This plan will also be saved in Fee Plans for future students.
                      </p>
                    </div>
                  </div>
                )}

                {sourceTab === "custom" && !isEditing && !isPlanFirstMode ? (
                  <div>
                    <label htmlFor="custom_sub_price" className="block text-sm font-medium text-slate-700">
                      Agreed Monthly Fee for {customerName} ({currency})
                    </label>
                    <input
                      id="custom_sub_price"
                      type="text"
                      inputMode="decimal"
                      required
                      value={customAgreedPrice}
                      onChange={(e) => {
                        setCustomAgreedTouched(true);
                        setCustomAgreedPrice(e.target.value);
                      }}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                      placeholder="Same as default fee unless discounted"
                    />
                    <p className="mt-1 text-xs text-slate-500">
                      Edit only if giving this student a custom/sibling rate.
                    </p>
                  </div>
                ) : (
                  <div>
                    <label htmlFor="sub_price" className="block text-sm font-medium text-slate-700">
                      Agreed Monthly Fee ({currency})
                    </label>
                    <input
                      id="sub_price"
                      type="text"
                      inputMode="decimal"
                      required
                      value={agreedPrice}
                      onChange={(e) => setAgreedPrice(e.target.value)}
                      className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                    />
                    <p className="mt-1 text-xs text-slate-500">
                      Pre-filled from plan default; edit to apply sibling or custom pricing.
                    </p>
                  </div>
                )}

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
                    {saving
                      ? "Saving..."
                      : isEditing
                        ? "Save Pricing"
                        : sourceTab === "custom" && !isPlanFirstMode
                          ? "Create & Assign Plan"
                          : "Assign Plan"}
                  </button>
                </div>
              </form>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
