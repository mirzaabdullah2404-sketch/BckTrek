import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { Link } from "react-router-dom";

import { ApiError, apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";
import { feeStatusLabel } from "../../lib/feeStatus";
import { compareMoney, formatCurrency } from "../../lib/money";
import { AssignPlanModal } from "../subscriptions/AssignPlanModal";
import type { ExitSummary } from "../subscriptions/types";
import type { Customer, CustomerDetail } from "./types";

export function CustomersPage() {
  const { workspace } = useAuth();
  const currency = workspace?.currency ?? "PKR";

  const [customers, setCustomers] = useState<Customer[]>([]);
  const [statusTab, setStatusTab] = useState<"active" | "inactive">("active");
  const [searchInput, setSearchInput] = useState("");
  const [debouncedQ, setDebouncedQ] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [formModalOpen, setFormModalOpen] = useState(false);
  const [editingCustomer, setEditingCustomer] = useState<Customer | null>(null);
  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [guardianName, setGuardianName] = useState("");
  const [guardianPhone, setGuardianPhone] = useState("");
  const [notes, setNotes] = useState("");
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [planTarget, setPlanTarget] = useState<Customer | null>(null);

  const [leaveStudent, setLeaveStudent] = useState<Customer | null>(null);
  const [leaveTarget, setLeaveTarget] = useState<CustomerDetail | null>(null);
  const [leaveExitSummary, setLeaveExitSummary] = useState<ExitSummary | null>(null);
  const [loadingLeave, setLoadingLeave] = useState(false);
  const [leaveReason, setLeaveReason] = useState("");
  const [leaving, setLeaving] = useState(false);
  const [leaveError, setLeaveError] = useState<string | null>(null);

  const [mutatingIds, setMutatingIds] = useState<Set<string>>(() => new Set());

  const requestIdRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const leaveAbortRef = useRef<AbortController | null>(null);
  const leaveReqIdRef = useRef(0);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQ(searchInput.trim());
    }, 300);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  useEffect(() => {
    return () => {
      leaveAbortRef.current?.abort();
    };
  }, []);

  const fetchCustomers = useCallback(async () => {
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    const reqId = ++requestIdRef.current;

    setLoading(true);
    setError(null);
    try {
      const params = new URLSearchParams({ status: statusTab });
      if (debouncedQ) {
        params.set("q", debouncedQ);
      }
      const data = await apiRequest<Customer[]>(`/api/v1/customers?${params.toString()}`, {
        signal: controller.signal,
      });
      if (reqId === requestIdRef.current) {
        setCustomers(data);
      }
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      if (reqId === requestIdRef.current) {
        setError(err instanceof ApiError ? err.message : "Failed to load students.");
      }
    } finally {
      if (reqId === requestIdRef.current) {
        setLoading(false);
      }
    }
  }, [statusTab, debouncedQ]);

  useEffect(() => {
    fetchCustomers();
    return () => abortRef.current?.abort();
  }, [fetchCustomers]);

  function handleTabChange(nextTab: "active" | "inactive") {
    leaveAbortRef.current?.abort();
    setLeaveStudent(null);
    setLeaveTarget(null);
    setLeaveExitSummary(null);
    setLeaveError(null);
    setLoadingLeave(false);
    setDebouncedQ(searchInput.trim());
    setStatusTab(nextTab);
  }

  function openCreateModal() {
    setEditingCustomer(null);
    setFullName("");
    setPhone("");
    setGuardianName("");
    setGuardianPhone("");
    setNotes("");
    setFormError(null);
    setFormModalOpen(true);
  }

  function openEditModal(customer: Customer) {
    setEditingCustomer(customer);
    setFullName(customer.full_name);
    setPhone(customer.phone);
    setGuardianName(customer.guardian_name ?? "");
    setGuardianPhone(customer.guardian_phone ?? "");
    setNotes(customer.notes ?? "");
    setFormError(null);
    setFormModalOpen(true);
  }

  async function saveCustomerAndMaybeBuildPlan(openPlanBuilder: boolean) {
    setFormError(null);

    const trimmedName = fullName.trim();
    if (!trimmedName || trimmedName.length > 120) {
      setFormError("Full name must be between 1 and 120 characters.");
      return;
    }
    if (!phone.trim()) {
      setFormError("Phone number is required.");
      return;
    }

    setSaving(true);
    try {
      const payload = {
        full_name: trimmedName,
        phone: phone.trim(),
        guardian_name: guardianName.trim() || null,
        guardian_phone: guardianPhone.trim() || null,
        notes: notes.trim() || null,
      };
      let createdCustomer: Customer | null = null;
      if (editingCustomer) {
        await apiRequest<Customer>(`/api/v1/customers/${editingCustomer.id}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
      } else {
        createdCustomer = await apiRequest<Customer>("/api/v1/customers", {
          method: "POST",
          body: JSON.stringify(payload),
        });
      }
      setFormModalOpen(false);
      if (!editingCustomer && statusTab !== "active") {
        setStatusTab("active");
      } else {
        await fetchCustomers();
      }
      if (openPlanBuilder && createdCustomer) {
        setPlanTarget(createdCustomer);
      }
    } catch (err) {
      setFormError(err instanceof ApiError ? err.message : "Failed to save student.");
    } finally {
      setSaving(false);
    }
  }

  async function handleSaveCustomer(e: FormEvent) {
    e.preventDefault();
    await saveCustomerAndMaybeBuildPlan(false);
  }

  async function openLeaveModal(customer: Customer) {
    leaveAbortRef.current?.abort();
    const controller = new AbortController();
    leaveAbortRef.current = controller;
    const reqId = ++leaveReqIdRef.current;

    setLeaveStudent(customer);
    setLeaveTarget(null);
    setLeaveExitSummary(null);
    setLeaveError(null);
    setLeaveReason("");
    setLoadingLeave(true);
    try {
      const detail = await apiRequest<CustomerDetail>(`/api/v1/customers/${customer.id}`, {
        signal: controller.signal,
      });
      if (reqId !== leaveReqIdRef.current || controller.signal.aborted) {
        return;
      }
      setLeaveTarget(detail);
      if (detail.active_subscription) {
        const summary = await apiRequest<ExitSummary>(
          `/api/v1/subscriptions/${detail.active_subscription.id}/exit-summary`,
          { signal: controller.signal },
        );
        if (reqId === leaveReqIdRef.current && !controller.signal.aborted) {
          setLeaveExitSummary(summary);
        }
      }
    } catch (err) {
      if (controller.signal.aborted || (err instanceof DOMException && err.name === "AbortError")) {
        return;
      }
      if (reqId === leaveReqIdRef.current) {
        setLeaveError(err instanceof ApiError ? err.message : "Failed to load student details.");
      }
    } finally {
      if (reqId === leaveReqIdRef.current && !controller.signal.aborted) {
        setLoadingLeave(false);
      }
    }
  }

  function closeLeaveModal() {
    leaveAbortRef.current?.abort();
    setLeaveStudent(null);
    setLeaveTarget(null);
    setLeaveExitSummary(null);
    setLoadingLeave(false);
    setLeaveError(null);
  }

  async function handleConfirmLeave(e: FormEvent) {
    e.preventDefault();
    if (!leaveStudent) return;
    setLeaving(true);
    setLeaveError(null);
    try {
      await apiRequest<Customer>(`/api/v1/customers/${leaveStudent.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          status: "inactive",
          cancellation_reason: leaveReason.trim() || null,
        }),
      });
      closeLeaveModal();
      await fetchCustomers();
    } catch (err) {
      setLeaveError(err instanceof ApiError ? err.message : "Failed to deactivate student.");
    } finally {
      setLeaving(false);
    }
  }

  async function handleReactivate(customer: Customer) {
    setMutatingIds((prev) => new Set(prev).add(customer.id));
    setError(null);
    try {
      await apiRequest<Customer>(`/api/v1/customers/${customer.id}`, {
        method: "PATCH",
        body: JSON.stringify({ status: "active" }),
      });
      await fetchCustomers();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to reactivate student.");
    } finally {
      setMutatingIds((prev) => {
        const next = new Set(prev);
        next.delete(customer.id);
        return next;
      });
    }
  }

  return (
    <div>
      <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h1 className="text-2xl font-semibold text-slate-900">Students</h1>
          <p className="mt-1 text-sm text-slate-600">
            Manage active and former students. Siblings can share the same guardian phone.
          </p>
        </div>

        <button
          type="button"
          onClick={openCreateModal}
          className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
        >
          Add Student
        </button>
      </div>

      <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="inline-flex rounded-lg border border-slate-200 bg-white p-1">
          <button
            type="button"
            onClick={() => handleTabChange("active")}
            className={`rounded-md px-3 py-1.5 text-sm font-medium ${
              statusTab === "active"
                ? "bg-slate-900 text-white"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            Active
          </button>
          <button
            type="button"
            onClick={() => handleTabChange("inactive")}
            className={`rounded-md px-3 py-1.5 text-sm font-medium ${
              statusTab === "inactive"
                ? "bg-slate-900 text-white"
                : "text-slate-600 hover:text-slate-900"
            }`}
          >
            Former / Inactive
          </button>
        </div>

        <input
          type="search"
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          placeholder="Search by name or phone..."
          className="w-full sm:w-72 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
        />
      </div>

      {error && (
        <div
          role="alert"
          className="mt-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
        >
          {error}
        </div>
      )}

      <div className="mt-4 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm">
        {loading ? (
          <div className="p-8 text-center text-sm text-slate-500">Loading students...</div>
        ) : customers.length === 0 ? (
          <div className="p-8 text-center text-sm text-slate-600">
            {debouncedQ
              ? "No students match your search."
              : statusTab === "active"
                ? "No active students yet. Add your first student to get started."
                : "No former students."}
          </div>
        ) : (
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500">
              <tr>
                <th className="px-4 py-3 font-medium">Student</th>
                <th className="px-4 py-3 font-medium">Plan</th>
                <th className="px-4 py-3 font-medium">Phone</th>
                <th className="px-4 py-3 font-medium">Guardian</th>
                <th className="px-4 py-3 font-medium">Status</th>
                <th className="px-4 py-3 font-medium text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-200">
              {customers.map((customer) => {
                const busy = mutatingIds.has(customer.id);
                const activeSub = customer.active_subscription ?? null;
                return (
                  <tr key={customer.id} className="hover:bg-slate-50">
                    <td className="px-4 py-3 font-medium text-slate-900">
                      <Link
                        to={`/customers/${customer.id}`}
                        className="hover:underline"
                      >
                        {customer.full_name}
                      </Link>
                    </td>
                    <td className="px-4 py-3">
                      {activeSub ? (
                        <div>
                          <div className="font-medium text-slate-900">{activeSub.plan_name}</div>
                          <div className="text-xs text-slate-500">
                            {formatCurrency(activeSub.agreed_price, currency)}/mo
                          </div>
                        </div>
                      ) : customer.status === "active" ? (
                        <span className="text-xs text-slate-400">No plan assigned</span>
                      ) : (
                        <span className="text-xs text-slate-400">—</span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-slate-700">{customer.phone}</td>
                    <td className="px-4 py-3 text-slate-600">
                      {customer.guardian_name || customer.guardian_phone ? (
                        <div>
                          <div>{customer.guardian_name ?? "—"}</div>
                          {customer.guardian_phone && (
                            <div className="text-xs text-slate-500">
                              {customer.guardian_phone}
                            </div>
                          )}
                        </div>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="px-4 py-3">
                      {customer.status === "active" ? (
                        <span className="inline-flex items-center rounded-full bg-emerald-50 px-2.5 py-0.5 text-xs font-medium text-emerald-700">
                          Active
                        </span>
                      ) : (
                        <span className="inline-flex items-center rounded-full bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-600">
                          Inactive
                        </span>
                      )}
                    </td>
                    <td className="px-4 py-3 text-right">
                      <div className="inline-flex flex-wrap items-center justify-end gap-1.5">
                        {customer.status === "active" && !activeSub && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => setPlanTarget(customer)}
                            className="rounded-md bg-slate-900 px-2.5 py-1 text-xs font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                          >
                            Build Plan
                          </button>
                        )}
                        {customer.status === "active" && activeSub && (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => setPlanTarget(customer)}
                            className="rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                          >
                            Edit Fee
                          </button>
                        )}
                        <Link
                          to={`/customers/${customer.id}`}
                          className="inline-block rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
                        >
                          View
                        </Link>
                        <button
                          type="button"
                          disabled={busy}
                          onClick={() => openEditModal(customer)}
                          className="rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                        >
                          Edit
                        </button>
                        {customer.status === "active" ? (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => openLeaveModal(customer)}
                            className="rounded-md border border-red-200 px-2.5 py-1 text-xs font-medium text-red-700 hover:bg-red-50 disabled:opacity-50"
                          >
                            Mark as Left
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={busy}
                            onClick={() => handleReactivate(customer)}
                            className="rounded-md border border-slate-300 px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-50"
                          >
                            Reactivate
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        )}
      </div>

      {formModalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 px-4"
        >
          <div className="w-full max-w-md rounded-xl bg-white p-6 shadow-lg">
            <h2 className="text-lg font-semibold text-slate-900">
              {editingCustomer ? "Edit Student" : "Add Student"}
            </h2>

            {formError && (
              <div
                role="alert"
                className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
              >
                {formError}
              </div>
            )}

            <form onSubmit={handleSaveCustomer} className="mt-4 space-y-4">
              <div>
                <label htmlFor="cust_name" className="block text-sm font-medium text-slate-700">
                  Full Name
                </label>
                <input
                  id="cust_name"
                  type="text"
                  required
                  maxLength={120}
                  value={fullName}
                  onChange={(e) => setFullName(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                  placeholder="Ali Raza"
                />
              </div>

              <div>
                <label htmlFor="cust_phone" className="block text-sm font-medium text-slate-700">
                  Phone Number
                </label>
                <input
                  id="cust_phone"
                  type="tel"
                  required
                  maxLength={30}
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                  placeholder="03001234567"
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor="guard_name" className="block text-sm font-medium text-slate-700">
                    Guardian Name (optional)
                  </label>
                  <input
                    id="guard_name"
                    type="text"
                    maxLength={120}
                    value={guardianName}
                    onChange={(e) => setGuardianName(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                  />
                </div>
                <div>
                  <label htmlFor="guard_phone" className="block text-sm font-medium text-slate-700">
                    Guardian Phone (optional)
                  </label>
                  <input
                    id="guard_phone"
                    type="tel"
                    maxLength={30}
                    value={guardianPhone}
                    onChange={(e) => setGuardianPhone(e.target.value)}
                    className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                    placeholder="03001234567"
                  />
                </div>
              </div>

              <div>
                <label htmlFor="cust_notes" className="block text-sm font-medium text-slate-700">
                  Notes (optional)
                </label>
                <textarea
                  id="cust_notes"
                  rows={2}
                  maxLength={1000}
                  value={notes}
                  onChange={(e) => setNotes(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                />
              </div>

              <div className="flex flex-wrap justify-end gap-2 pt-2">
                <button
                  type="button"
                  disabled={saving}
                  onClick={() => setFormModalOpen(false)}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-100"
                >
                  Cancel
                </button>
                {!editingCustomer && (
                  <button
                    type="button"
                    disabled={saving}
                    onClick={() => void saveCustomerAndMaybeBuildPlan(true)}
                    className="rounded-lg border border-slate-900 px-4 py-2 text-sm font-medium text-slate-900 hover:bg-slate-50 disabled:opacity-50"
                  >
                    {saving ? "Saving..." : "Save & Build Plan"}
                  </button>
                )}
                <button
                  type="submit"
                  disabled={saving}
                  className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
                >
                  {saving ? "Saving..." : "Save Student"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {leaveStudent && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 px-4"
        >
          <div className="w-full max-w-md rounded-xl bg-white p-6 shadow-lg">
            <h2 className="text-lg font-semibold text-slate-900">
              Mark {leaveStudent.full_name} as Left?
            </h2>

            {loadingLeave ? (
              <div className="py-4 text-sm text-slate-500">
                Checking active subscription & current month balance...
              </div>
            ) : leaveTarget?.active_subscription ? (
              <div className="mt-3 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900 space-y-1">
                <div>
                  This student currently has an active plan:{" "}
                  <strong>{leaveTarget.active_subscription.plan_name}</strong> (
                  {formatCurrency(leaveTarget.active_subscription.agreed_price, currency)}).
                  Marking them inactive will automatically cancel this subscription.
                </div>
                {leaveExitSummary && (
                  <div className="font-medium">
                    Current month pending balance:{" "}
                    {formatCurrency(leaveExitSummary.pending_balance, currency)} (
                    {feeStatusLabel(leaveExitSummary.fee_status)}).{" "}
                    {compareMoney(leaveExitSummary.pending_balance, "0.00") > 0 &&
                      "You can settle this exit balance from the student's profile page."}
                  </div>
                )}
              </div>
            ) : !leaveError ? (
              <p className="mt-2 text-sm text-slate-600">
                This student will move to the Former / Inactive tab and can be reactivated later.
              </p>
            ) : null}

            {leaveError && (
              <div
                role="alert"
                className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
              >
                {leaveError}
              </div>
            )}

            <form onSubmit={handleConfirmLeave} className="mt-4 space-y-4">
              <div>
                <label htmlFor="leave_reason" className="block text-sm font-medium text-slate-700">
                  Reason (optional)
                </label>
                <input
                  id="leave_reason"
                  type="text"
                  maxLength={500}
                  value={leaveReason}
                  onChange={(e) => setLeaveReason(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                  placeholder="e.g. Completed exams, moved city"
                />
              </div>

              <div className="flex justify-end gap-3 pt-2">
                <button
                  type="button"
                  disabled={leaving}
                  onClick={closeLeaveModal}
                  className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-100"
                >
                  Keep Active
                </button>
                <button
                  type="submit"
                  disabled={leaving || loadingLeave || Boolean(leaveError)}
                  className="rounded-lg bg-red-600 px-4 py-2 text-sm font-medium text-white hover:bg-red-700 disabled:opacity-50"
                >
                  {leaving ? "Updating..." : "Confirm Mark as Left"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
      {planTarget && (
        <AssignPlanModal
          customerId={planTarget.id}
          customerName={planTarget.full_name}
          existingSubscription={planTarget.active_subscription ?? null}
          onClose={() => setPlanTarget(null)}
          onSaved={() => {
            setPlanTarget(null);
            void fetchCustomers();
          }}
        />
      )}
    </div>
  );
}
