import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { ApiError, apiRequest } from "../../lib/api";
import { useAuth } from "../../lib/auth";

export function VerifyEmailPage() {
  const [searchParams] = useSearchParams();
  const { user, refreshMe } = useAuth();
  const urlToken = searchParams.get("token") ?? "";
  const autoSubmittedRef = useRef(false);

  const [manualToken, setManualToken] = useState(urlToken);
  const [resendEmail, setResendEmail] = useState(user?.email ?? "");
  const [verifying, setVerifying] = useState(Boolean(urlToken));
  const [resending, setResending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [verifiedMessage, setVerifiedMessage] = useState<string | null>(null);
  const [resendMessage, setResendMessage] = useState<string | null>(null);

  async function submitVerification(tokenValue: string) {
    setError(null);
    setVerifiedMessage(null);
    setVerifying(true);
    try {
      const res = await apiRequest<{ message: string; email_verified: boolean }>(
        "/api/v1/auth/verify-email",
        {
          method: "POST",
          skipAuthRedirect: true,
          body: JSON.stringify({ token: tokenValue.trim() }),
        },
      );
      setVerifiedMessage(res.message);
      if (user) {
        await refreshMe();
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Email verification failed.");
    } finally {
      setVerifying(false);
    }
  }

  useEffect(() => {
    if (urlToken && !autoSubmittedRef.current) {
      autoSubmittedRef.current = true;
      void submitVerification(urlToken);
    }
  }, [urlToken]);

  async function handleManualVerify(event: FormEvent) {
    event.preventDefault();
    await submitVerification(manualToken);
  }

  async function handleResend(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setResendMessage(null);
    setResending(true);
    try {
      const res = await apiRequest<{ message: string }>("/api/v1/auth/resend-verification", {
        method: "POST",
        skipAuthRedirect: true,
        body: JSON.stringify({ email: resendEmail }),
      });
      setResendMessage(res.message);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not resend verification email.");
    } finally {
      setResending(false);
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center px-4">
      <div className="w-full max-w-md rounded-xl border border-slate-200 bg-white p-8 shadow-sm">
        <h1 className="text-2xl font-semibold text-slate-900">Email verification</h1>
        <p className="mt-1 text-sm text-slate-600">
          Confirm your workspace owner email address.
        </p>

        {verifying && (
          <div className="mt-4 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-sm text-slate-700">
            Verifying your email address...
          </div>
        )}

        {error && (
          <div className="mt-4 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
            {error}
          </div>
        )}

        {verifiedMessage && (
          <div className="mt-4 space-y-4">
            <div className="rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
              {verifiedMessage}
            </div>
            <Link
              to={user ? "/dashboard" : "/login"}
              className="block w-full rounded-lg bg-slate-900 px-4 py-2.5 text-center text-sm font-medium text-white hover:bg-slate-800"
            >
              {user ? "Return to dashboard" : "Continue to sign in"}
            </Link>
          </div>
        )}

        {!verifiedMessage && !verifying && (
          <>
            <form onSubmit={handleManualVerify} className="mt-6 space-y-3">
              <div>
                <label htmlFor="verify_token" className="block text-sm font-medium text-slate-700">
                  Verification token
                </label>
                <input
                  id="verify_token"
                  type="text"
                  required
                  value={manualToken}
                  onChange={(e) => setManualToken(e.target.value)}
                  className="mt-1 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                  placeholder="Paste verification token"
                />
              </div>
              <button
                type="submit"
                className="w-full rounded-lg bg-slate-900 px-4 py-2.5 text-sm font-medium text-white hover:bg-slate-800"
              >
                Verify email
              </button>
            </form>

            <div className="mt-6 border-t border-slate-200 pt-5">
              <p className="text-sm font-medium text-slate-800">Need a fresh link?</p>
              {resendMessage && (
                <div className="mt-2 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
                  {resendMessage}
                </div>
              )}
              <form onSubmit={handleResend} className="mt-3 space-y-3">
                <input
                  type="email"
                  required
                  value={resendEmail}
                  onChange={(e) => setResendEmail(e.target.value)}
                  placeholder="owner@example.com"
                  className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
                />
                <button
                  type="submit"
                  disabled={resending}
                  className="w-full rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                >
                  {resending ? "Sending..." : "Resend verification email"}
                </button>
              </form>
            </div>
          </>
        )}

        <p className="mt-6 text-center text-sm text-slate-600">
          <Link to={user ? "/dashboard" : "/login"} className="font-medium text-slate-900 underline">
            {user ? "Back to dashboard" : "Back to sign in"}
          </Link>
        </p>
      </div>
    </div>
  );
}
