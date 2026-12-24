import { useState } from "react";
import { BrowserRouter, Link, NavLink, Navigate, Outlet, Route, Routes } from "react-router-dom";

import { ApiError, apiRequest } from "./lib/api";
import { AuthProvider, useAuth } from "./lib/auth";
import { LoginPage } from "./modules/auth/LoginPage";
import { RegisterPage } from "./modules/auth/RegisterPage";
import { ForgotPasswordPage } from "./modules/auth/ForgotPasswordPage";
import { ResetPasswordPage } from "./modules/auth/ResetPasswordPage";
import { VerifyEmailPage } from "./modules/auth/VerifyEmailPage";
import { WorkspaceSettingsPage } from "./modules/auth/WorkspaceSettingsPage";
import { CustomerDetailPage } from "./modules/customers/CustomerDetailPage";
import { CustomersPage } from "./modules/customers/CustomersPage";
import { DashboardPage } from "./modules/dashboard/DashboardPage";
import { PlansPage } from "./modules/plans/PlansPage";

const DEFAULT_AUTH_ROUTE = "/dashboard";

function BootstrapFallback() {
  const { bootstrapError, retryBootstrap, logout } = useAuth();
  if (!bootstrapError) {
    return (
      <div className="min-h-screen flex items-center justify-center text-sm text-slate-500">
        Loading workspace...
      </div>
    );
  }
  return (
    <div className="min-h-screen flex items-center justify-center px-4 bg-slate-50">
      <div className="max-w-md w-full rounded-xl border border-slate-200 bg-white p-6 shadow-sm">
        <h2 className="text-lg font-semibold text-slate-900">Unable to load workspace</h2>
        <p className="mt-2 text-sm text-slate-600">{bootstrapError}</p>
        <div className="mt-4 flex gap-3">
          <button
            type="button"
            onClick={retryBootstrap}
            className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-800"
          >
            Retry
          </button>
          <button
            type="button"
            onClick={logout}
            className="rounded-lg border border-slate-300 px-4 py-2 text-sm text-slate-700 hover:bg-slate-100"
          >
            Sign out
          </button>
        </div>
      </div>
    </div>
  );
}

function RequireAuth() {
  const { isAuthenticated, isInitializing, bootstrapError } = useAuth();
  if (isInitializing || bootstrapError) {
    return <BootstrapFallback />;
  }
  return isAuthenticated ? <AppShell /> : <Navigate to="/login" replace />;
}

function RedirectIfAuth({ children }: { children: React.ReactNode }) {
  const { isAuthenticated, isInitializing, bootstrapError } = useAuth();
  if (isInitializing || bootstrapError) {
    return <BootstrapFallback />;
  }
  return isAuthenticated ? <Navigate to={DEFAULT_AUTH_ROUTE} replace /> : <>{children}</>;
}

function AppShell() {
  const { workspace, user, logout } = useAuth();
  const [resendingVerify, setResendingVerify] = useState(false);
  const [verifyNotice, setVerifyNotice] = useState<string | null>(null);

  const navLinkClass = ({ isActive }: { isActive: boolean }) =>
    isActive
      ? "font-medium text-slate-900 border-b-2 border-slate-900 pb-0.5"
      : "text-slate-600 hover:text-slate-900";

  async function handleResendVerification() {
    if (!user?.email) return;
    setResendingVerify(true);
    setVerifyNotice(null);
    try {
      const res = await apiRequest<{ message: string }>("/api/v1/auth/resend-verification", {
        method: "POST",
        body: JSON.stringify({ email: user.email }),
      });
      setVerifyNotice(res.message);
    } catch (err) {
      setVerifyNotice(
        err instanceof ApiError ? err.message : "Could not resend verification email.",
      );
    } finally {
      setResendingVerify(false);
    }
  }

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-2 px-4 py-3">
          <div className="flex items-center gap-6">
            <span className="font-semibold text-slate-900">
              {workspace?.business_name ?? "Workspace"}
            </span>
            <nav className="flex items-center gap-5 text-sm">
              <NavLink to="/dashboard" className={navLinkClass}>
                Dashboard
              </NavLink>
              <NavLink to="/customers" className={navLinkClass}>
                Students
              </NavLink>
              <NavLink to="/plans" className={navLinkClass}>
                Plans
              </NavLink>
              <NavLink to="/settings" className={navLinkClass}>
                Settings
              </NavLink>
            </nav>
          </div>
          <div className="flex items-center gap-4 text-sm">
            <span className="hidden sm:inline text-slate-500">{user?.email}</span>
            <button
              type="button"
              onClick={logout}
              className="rounded-md border border-slate-300 px-3 py-1.5 text-slate-700 hover:bg-slate-100"
            >
              Log out
            </button>
          </div>
        </div>
      </header>
      {user && !user.email_verified && (
        <div className="border-b border-amber-200 bg-amber-50">
          <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-2 px-4 py-2.5 text-sm text-amber-900">
            <div>
              <span className="font-medium">Verify your email address:</span>{" "}
              <span>{verifyNotice ?? `Check ${user.email} for your verification link.`}</span>
            </div>
            <div className="flex items-center gap-3">
              <button
                type="button"
                disabled={resendingVerify}
                onClick={handleResendVerification}
                className="rounded-md border border-amber-300 bg-white px-2.5 py-1 text-xs font-medium text-amber-900 hover:bg-amber-100 disabled:opacity-50"
              >
                {resendingVerify ? "Sending..." : "Resend email"}
              </button>
              <Link
                to="/verify-email"
                className="text-xs font-medium text-amber-900 underline hover:text-amber-700"
              >
                Verify with token
              </Link>
            </div>
          </div>
        </div>
      )}
      <main className="mx-auto max-w-5xl px-4 py-8">
        <Outlet />
      </main>
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AuthProvider>
        <Routes>
          <Route
            path="/login"
            element={
              <RedirectIfAuth>
                <LoginPage />
              </RedirectIfAuth>
            }
          />
          <Route
            path="/register"
            element={
              <RedirectIfAuth>
                <RegisterPage />
              </RedirectIfAuth>
            }
          />
          <Route
            path="/forgot-password"
            element={
              <RedirectIfAuth>
                <ForgotPasswordPage />
              </RedirectIfAuth>
            }
          />
          <Route path="/reset-password" element={<ResetPasswordPage />} />
          <Route path="/verify-email" element={<VerifyEmailPage />} />
          <Route element={<RequireAuth />}>
            <Route path="/" element={<Navigate to={DEFAULT_AUTH_ROUTE} replace />} />
            <Route path="/dashboard" element={<DashboardPage />} />
            <Route path="/customers" element={<CustomersPage />} />
            <Route path="/customers/:customerId" element={<CustomerDetailPage />} />
            <Route path="/plans" element={<PlansPage />} />
            <Route path="/settings" element={<WorkspaceSettingsPage />} />
          </Route>
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </AuthProvider>
    </BrowserRouter>
  );
}
