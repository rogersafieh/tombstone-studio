import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { ApiError, AUTH_REQUIRED_EVENT, REAUTHENTICATED_EVENT, auth, setCsrfToken } from "./api";
import type { AuthState, Role, User } from "./authTypes";

type Status = "loading" | "anonymous" | "authenticated";

interface AuthContextValue {
  status: Status;
  user: User | null;
  session: AuthState["session"] | null;
  /** True after the server answered 401 while signed in: a dialog asks for the password again. */
  expired: boolean;
  login: (username: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
  refresh: () => Promise<void>;
  passwordChanged: () => Promise<void>;
}

const Ctx = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<Status>("loading");
  const [state, setState] = useState<AuthState | null>(null);
  const [expired, setExpired] = useState(false);

  const apply = useCallback((s: AuthState | null) => {
    setState(s);
    setCsrfToken(s?.csrf_token ?? null);
    setStatus(s ? "authenticated" : "anonymous");
  }, []);

  const refresh = useCallback(async () => {
    try {
      apply(await auth.me());
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) apply(null);
      else {
        // Server unreachable: stay on the sign-in page rather than pretending to be signed in.
        apply(null);
      }
    }
  }, [apply]);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  useEffect(() => {
    const onRequired = () => setExpired((was) => was || status === "authenticated");
    window.addEventListener(AUTH_REQUIRED_EVENT, onRequired);
    return () => window.removeEventListener(AUTH_REQUIRED_EVENT, onRequired);
  }, [status]);

  const login = useCallback(
    async (username: string, password: string) => {
      const s = await auth.login(username, password);
      const wasExpired = expired;
      apply(s);
      setExpired(false);
      if (wasExpired) window.dispatchEvent(new Event(REAUTHENTICATED_EVENT));
      return s.user;
    },
    [apply, expired],
  );

  const logout = useCallback(async () => {
    try {
      await auth.logout();
    } catch {
      /* already signed out */
    }
    setExpired(false);
    apply(null);
  }, [apply]);

  const passwordChanged = useCallback(async () => {
    await refresh();
  }, [refresh]);

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user: state?.user ?? null,
      session: state?.session ?? null,
      expired,
      login,
      logout,
      refresh,
      passwordChanged,
    }),
    [status, state, expired, login, logout, refresh, passwordChanged],
  );
  return <Ctx.Provider value={value}>{children}</Ctx.Provider>;
}

export function useAuth(): AuthContextValue {
  const v = useContext(Ctx);
  if (!v) throw new Error("useAuth outside AuthProvider");
  return v;
}

export const isStaff = (u: User | null | undefined) => !!u && (u.role === "admin" || u.role === "researcher");
export const isAdmin = (u: User | null | undefined) => !!u && u.role === "admin";
export const hasRole = (u: User | null | undefined, roles: Role[]) => !!u && roles.includes(u.role);
