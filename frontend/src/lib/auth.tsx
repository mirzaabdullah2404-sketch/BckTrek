import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";

import {
  ApiError,
  apiRequest,
  getStoredToken,
  setStoredToken,
  setUnauthorizedHandler,
} from "./api";

export interface User {
  id: string;
  tenant_id: string;
  email: string;
  role: string;
  email_verified: boolean;
  email_verified_at: string | null;
}

export interface Workspace {
  id: string;
  business_name: string;
  currency: string;
  timezone: string;
  owner_whatsapp_number: string | null;
  grace_period_days: number;
  is_active: boolean;
  created_at: string;
}

export interface AuthResponse {
  access_token: string;
  token_type: string;
  user: User;
  workspace: Workspace;
}

export interface MeResponse {
  user: User;
  workspace: Workspace;
}

export interface RegisterInput {
  business_name: string;
  email: string;
  password: string;
  currency: string;
  timezone: string;
  owner_whatsapp_number: string | null;
}

export interface LoginInput {
  email: string;
  password: string;
}

interface AuthContextValue {
  user: User | null;
  workspace: Workspace | null;
  isAuthenticated: boolean;
  isInitializing: boolean;
  bootstrapError: string | null;
  retryBootstrap: () => void;
  refreshMe: () => Promise<void>;
  login: (input: LoginInput) => Promise<void>;
  register: (input: RegisterInput) => Promise<void>;
  logout: () => void;
  setWorkspace: (ws: Workspace) => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [token, setToken] = useState<string | null>(() => getStoredToken());
  const [user, setUser] = useState<User | null>(null);
  const [workspace, setWorkspaceState] = useState<Workspace | null>(null);
  const [isInitializing, setIsInitializing] = useState<boolean>(() => Boolean(getStoredToken()));
  const [bootstrapError, setBootstrapError] = useState<string | null>(null);
  const [bootstrapAttempt, setBootstrapAttempt] = useState(0);
  const hydratedTokenRef = useRef<string | null>(null);

  const logout = useCallback(() => {
    hydratedTokenRef.current = null;
    setStoredToken(null);
    setToken(null);
    setUser(null);
    setWorkspaceState(null);
    setBootstrapError(null);
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(logout);
    return () => setUnauthorizedHandler(null);
  }, [logout]);

  useEffect(() => {
    function handleStorageChange(event: StorageEvent) {
      if (event.key === null || event.key === "bcktrek_access_token") {
        const nextToken = getStoredToken();
        if (nextToken !== hydratedTokenRef.current) {
          hydratedTokenRef.current = null;
        }
        setToken(nextToken);
        if (!nextToken) {
          setUser(null);
          setWorkspaceState(null);
          setBootstrapError(null);
        }
      }
    }
    window.addEventListener("storage", handleStorageChange);
    return () => window.removeEventListener("storage", handleStorageChange);
  }, []);

  useEffect(() => {
    if (!token) {
      setIsInitializing(false);
      setBootstrapError(null);
      return;
    }

    // Skip redundant /auth/me fetch right after login/register already hydrated user & workspace.
    if (hydratedTokenRef.current === token && bootstrapAttempt === 0) {
      setIsInitializing(false);
      return;
    }

    let cancelled = false;
    setIsInitializing(true);
    setBootstrapError(null);

    apiRequest<MeResponse>("/api/v1/auth/me")
      .then((me) => {
        if (!cancelled) {
          hydratedTokenRef.current = token;
          setUser(me.user);
          setWorkspaceState(me.workspace);
        }
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          logout();
        } else {
          setBootstrapError(
            err instanceof Error ? err.message : "Could not connect to server.",
          );
        }
      })
      .finally(() => {
        if (!cancelled) {
          setIsInitializing(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [token, bootstrapAttempt, logout]);

  const applyAuth = useCallback((data: AuthResponse) => {
    hydratedTokenRef.current = data.access_token;
    setStoredToken(data.access_token);
    setToken(data.access_token);
    setUser(data.user);
    setWorkspaceState(data.workspace);
    setBootstrapError(null);
    setIsInitializing(false);
  }, []);

  const login = useCallback(
    async (input: LoginInput) => {
      const data = await apiRequest<AuthResponse>("/api/v1/auth/login", {
        method: "POST",
        body: JSON.stringify(input),
        skipAuthRedirect: true,
      });
      applyAuth(data);
    },
    [applyAuth],
  );

  const register = useCallback(
    async (input: RegisterInput) => {
      const data = await apiRequest<AuthResponse>("/api/v1/auth/register", {
        method: "POST",
        body: JSON.stringify(input),
        skipAuthRedirect: true,
      });
      applyAuth(data);
    },
    [applyAuth],
  );

  const retryBootstrap = useCallback(() => {
    setBootstrapAttempt((n) => n + 1);
  }, []);

  const refreshMe = useCallback(async () => {
    if (!token) return;
    const me = await apiRequest<MeResponse>("/api/v1/auth/me");
    hydratedTokenRef.current = token;
    setUser(me.user);
    setWorkspaceState(me.workspace);
  }, [token]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      workspace,
      isAuthenticated: Boolean(token && user && workspace),
      isInitializing,
      bootstrapError,
      retryBootstrap,
      refreshMe,
      login,
      register,
      logout,
      setWorkspace: setWorkspaceState,
    }),
    [
      token,
      user,
      workspace,
      isInitializing,
      bootstrapError,
      retryBootstrap,
      refreshMe,
      login,
      register,
      logout,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
