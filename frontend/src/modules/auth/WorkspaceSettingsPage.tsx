import { useEffect, useState, type FormEvent } from "react";

import { ApiError, apiRequest } from "../../lib/api";
import { useAuth, type Workspace } from "../../lib/auth";

const COMMON_TIMEZONES = [
  "Asia/Karachi",
  "Asia/Dubai",
  "Asia/Riyadh",
  "Asia/Kolkata",
  "Europe/London",
  "America/New_York",
  "UTC",
];

export function WorkspaceSettingsPage() {
  const { workspace, setWorkspace } = useAuth();

  const [businessName, setBusinessName] = useState(workspace?.business_name ?? "");
  const [currency, setCurrency] = useState(workspace?.currency ?? "PKR");
  const [timezone, setTimezone] = useState(workspace?.timezone ?? "Asia/Karachi");
  const [ownerWhatsapp, setOwnerWhatsapp] = useState(workspace?.owner_whatsapp_number ?? "");
  const [gracePeriodDays, setGracePeriodDays] = useState(
    String(workspace?.grace_period_days ?? 5),
  );

  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [savedMsg, setSavedMsg] = useState<string | null>(null);

  useEffect(() => {
    if (workspace) {
      setBusinessName(workspace.business_name);
      setCurrency(workspace.currency);
      setTimezone(workspace.timezone);
      setOwnerWhatsapp(workspace.owner_whatsapp_number ?? "");
      setGracePeriodDays(String(workspace.grace_period_days));
    }
  }, [workspace]);

  function clearFeedback() {
    if (error) setError(null);
    if (savedMsg) setSavedMsg(null);
  }

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSavedMsg(null);

    if (businessName.trim().length < 2) {
      setError("Business name must be at least 2 characters.");
      return;
    }
    const parsedGrace = Number(gracePeriodDays);
    if (!Number.isInteger(parsedGrace) || parsedGrace < 0 || parsedGrace > 28) {
      setError("Grace period must be a whole number between 0 and 28.");
      return;
    }

    setSaving(true);
    try {
      const updated = await apiRequest<Workspace>("/api/v1/workspace", {
        method: "PATCH",
        body: JSON.stringify({
          business_name: businessName,
          currency,
          timezone,
          owner_whatsapp_number: ownerWhatsapp.trim() ? ownerWhatsapp.trim() : null,
          grace_period_days: parsedGrace,
        }),
      });
      setWorkspace(updated);
      setSavedMsg("Workspace settings saved.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to save settings.");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="max-w-2xl">
      <h1 className="text-2xl font-semibold text-slate-900">Workspace Settings</h1>
      <p className="mt-1 text-sm text-slate-600">
        Configure your business name, billing timezone, grace period, and owner WhatsApp number.
      </p>

      {error && (
        <div
          role="alert"
          className="mt-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700"
        >
          {error}
        </div>
      )}

      {savedMsg && (
        <div
          role="status"
          className="mt-4 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800"
        >
          {savedMsg}
        </div>
      )}

      <form
        onSubmit={handleSubmit}
        className="mt-6 space-y-5 rounded-xl border border-slate-200 bg-white p-6 shadow-sm"
      >
        <div>
          <label htmlFor="ws_business_name" className="block text-sm font-medium text-slate-700">
            Business Name
          </label>
          <input
            id="ws_business_name"
            type="text"
            required
            minLength={2}
            value={businessName}
            onChange={(e) => {
              clearFeedback();
              setBusinessName(e.target.value);
            }}
            className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
          />
        </div>

        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div>
            <label htmlFor="ws_currency" className="block text-sm font-medium text-slate-700">
              Currency
            </label>
            <input
              id="ws_currency"
              type="text"
              required
              maxLength={10}
              value={currency}
              onChange={(e) => {
                clearFeedback();
                setCurrency(e.target.value.toUpperCase());
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="ws_grace" className="block text-sm font-medium text-slate-700">
              Grace Period (days)
            </label>
            <input
              id="ws_grace"
              type="number"
              required
              min={0}
              max={28}
              value={gracePeriodDays}
              onChange={(e) => {
                clearFeedback();
                setGracePeriodDays(e.target.value);
              }}
              className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
            />
            <p className="mt-1 text-xs text-slate-500">
              Default is 5 (days 1–5 are due; day 6+ is overdue).
            </p>
          </div>
        </div>

        <div>
          <label htmlFor="ws_timezone" className="block text-sm font-medium text-slate-700">
            IANA Timezone
          </label>
          <input
            id="ws_timezone"
            type="text"
            list="iana-timezones"
            required
            value={timezone}
            onChange={(e) => {
              clearFeedback();
              setTimezone(e.target.value);
            }}
            className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
            placeholder="Asia/Karachi"
          />
          <datalist id="iana-timezones">
            {COMMON_TIMEZONES.map((tz) => (
              <option key={tz} value={tz} />
            ))}
          </datalist>
        </div>

        <div>
          <label htmlFor="ws_whatsapp" className="block text-sm font-medium text-slate-700">
            Owner WhatsApp Number
          </label>
          <input
            id="ws_whatsapp"
            type="tel"
            value={ownerWhatsapp}
            onChange={(e) => {
              clearFeedback();
              setOwnerWhatsapp(e.target.value);
            }}
            className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
            placeholder="923001234567"
          />
          <p className="mt-1 text-xs text-slate-500">
            Only this number can run WhatsApp commands (PAID, PRICE, LEFT) in M7.
          </p>
        </div>

        <div className="pt-2">
          <button
            type="submit"
            disabled={saving}
            className="rounded-lg bg-slate-900 px-5 py-2.5 text-sm font-medium text-white hover:bg-slate-800 disabled:opacity-50"
          >
            {saving ? "Saving..." : "Save Settings"}
          </button>
        </div>
      </form>
    </div>
  );
}
