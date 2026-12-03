"use client";

/**
 * Auth context — the single source of truth for the authenticated user
 * on the client side.
 *
 * Lifecycle:
 *   1. On mount, checks localStorage for an existing access token.
 *   2. If a token exists, calls GET /auth/me/ to fetch the user object.
 *   3. While checking, `isLoading` is true — callers should render a
 *      loading state rather than redirecting (avoids auth-check flash).
 *   4. If the token is invalid/expired, the user is set to null and
 *      tokens are cleared.
 *
 * Security note: the frontend guard is UX only. The real authorization
 * boundary is the Django API — every endpoint validates the JWT server-side.
 */

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";

import {
  changePassword as apiChangePassword,
  clearTokens,
  getAccessToken,
  getMe,
  login as apiLogin,
  register as apiRegister,
  SESSION_EXPIRED_EVENT,
  setTokens,
  updateMe,
  type ProfileChanges,
} from "./api";
import type { User } from "@/types/api";

// ── Types ─────────────────────────────────────────────────────────────────────

interface AuthContextValue {
  user: User | null;
  isLoading: boolean;
  isAuthenticated: boolean;
  login: (email: string, password: string) => Promise<void>;
  register: (data: {
    email: string;
    first_name: string;
    last_name: string;
    password: string;
    password_confirm: string;
  }) => Promise<void>;
  logout: () => void;
  /** Save changes to the user's own account; the context user is updated. */
  updateProfile: (changes: ProfileChanges) => Promise<void>;
  /** Change the password; this browser switches to the new tokens. */
  changePassword: (currentPassword: string, newPassword: string) => Promise<void>;
}

interface AuthState {
  user: User | null;
  isLoading: boolean;
}

const AuthContext = createContext<AuthContextValue | null>(null);

// ── Provider ──────────────────────────────────────────────────────────────────

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<AuthState>({
    user: null,
    isLoading: true, // start loading until the initial token check completes
  });

  // ── Initial auth check ─────────────────────────────────────────────────────
  useEffect(() => {
    const token = getAccessToken();
    if (!token) {
      setState({ user: null, isLoading: false });
      return;
    }

    // Token exists — verify it by fetching the user.
    getMe()
      .then((user) => {
        setState({ user, isLoading: false });
      })
      .catch(() => {
        // Token is invalid or expired — clean up.
        clearTokens();
        setState({ user: null, isLoading: false });
      });
  }, []);

  // The API client could not renew the session: sign the user out (the
  // auth guard then sends them to the login page).
  useEffect(() => {
    const onExpired = () => setState({ user: null, isLoading: false });
    window.addEventListener(SESSION_EXPIRED_EVENT, onExpired);
    return () => window.removeEventListener(SESSION_EXPIRED_EVENT, onExpired);
  }, []);

  // ── Actions ─────────────────────────────────────────────────────────────────

  const login = useCallback(async (email: string, password: string) => {
    const tokens = await apiLogin(email, password);
    setTokens(tokens);
    // Fetch the user object so the context has it immediately.
    const user = await getMe();
    setState({ user, isLoading: false });
  }, []);

  const register = useCallback(
    async (data: {
      email: string;
      first_name: string;
      last_name: string;
      password: string;
      password_confirm: string;
    }) => {
      // Registration returns the user object but does not auto-login.
      // We auto-login so the user lands on the dashboard without a second step.
      await apiRegister(data);
      const tokens = await apiLogin(data.email, data.password);
      setTokens(tokens);
      const user = await getMe();
      setState({ user, isLoading: false });
    },
    []
  );

  const logout = useCallback(() => {
    clearTokens();
    setState({ user: null, isLoading: false });
  }, []);

  const updateProfile = useCallback(async (changes: ProfileChanges) => {
    const user = await updateMe(changes);
    setState({ user, isLoading: false });
  }, []);

  const changePassword = useCallback(async (currentPassword: string, newPassword: string) => {
    setTokens(await apiChangePassword(currentPassword, newPassword));
  }, []);

  const value: AuthContextValue = {
    user: state.user,
    isLoading: state.isLoading,
    isAuthenticated: state.user !== null,
    login,
    register,
    logout,
    updateProfile,
    changePassword,
  };

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

// ── Hook ──────────────────────────────────────────────────────────────────────

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (ctx === null) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return ctx;
}
