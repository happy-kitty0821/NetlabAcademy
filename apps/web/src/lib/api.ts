/**
 * API client for the NetLab Academy backend.
 *
 * Every request goes through `apiFetch`, which prefixes the base URL, sends
 * the access token, renews it with the refresh token when it has expired
 * (once, then retries the request), and throws a typed APIError on non-2xx
 * responses.  When renewal fails the tokens are cleared and
 * SESSION_EXPIRED_EVENT is dispatched so the app returns to the login page.
 */

import type { APIError, AuthTokens, User, WorkspacePrefs } from "@/types/api";

// Always relative in production — requests go through the Next.js proxy
// rewrite (/api/* → http://backend/api/*).  NEXT_PUBLIC_API_URL can override
// this for local dev if needed, but the fallback must stay relative so the
// deployed build never hard-codes localhost.
const BASE_URL = process.env.NEXT_PUBLIC_API_URL ?? "/api/v1";

// ── Token storage ────────────────────────────────────────────────────────────

const TOKEN_KEY = "netlab_access";
const REFRESH_KEY = "netlab_refresh";

export function getAccessToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem(TOKEN_KEY);
}

export function setTokens(tokens: AuthTokens): void {
  localStorage.setItem(TOKEN_KEY, tokens.access);
  localStorage.setItem(REFRESH_KEY, tokens.refresh);
}

export function clearTokens(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(REFRESH_KEY);
}

// ── Core fetch ───────────────────────────────────────────────────────────────

interface FetchOptions extends RequestInit {
  authenticated?: boolean;
}

/**
 * Open a streaming GET (server-sent events) with the user's token, renewing
 * it once on 401 as apiFetch does.  Returns the response unread: the caller
 * reads its body as it arrives.
 */
export async function apiStream(path: string, signal: AbortSignal): Promise<Response> {
  const send = () => {
    const token = getAccessToken();
    return fetch(`${BASE_URL}${path}`, {
      headers: { Accept: "text/event-stream", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      cache: "no-store",
      signal,
    });
  };
  let response = await send();
  if (response.status === 401 && getAccessToken() && (await refreshAccessToken())) {
    response = await send();
  }
  return response;
}

/**
 * POST a JSON body and get the answer unread (a file to download), with the
 * user's token, renewing it once on 401 as apiFetch does.  Throws an
 * APIError on non-2xx responses.
 */
async function postForFile(path: string, body: unknown): Promise<Response> {
  const send = () => {
    const token = getAccessToken();
    return fetch(`${BASE_URL}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
      body: JSON.stringify(body),
    });
  };
  let response = await send();
  if (response.status === 401 && getAccessToken() && (await refreshAccessToken())) {
    response = await send();
  }
  if (!response.ok) {
    throw (await response.json().catch(() => ({
      error: { code: "unknown", message: response.statusText },
    }))) as APIError;
  }
  return response;
}

export async function apiPostText(path: string, body: unknown): Promise<string> {
  return (await postForFile(path, body)).text();
}

export async function apiPostBlob(path: string, body: unknown): Promise<Blob> {
  return (await postForFile(path, body)).blob();
}

/** Dispatched on window when the session cannot be renewed. */
export const SESSION_EXPIRED_EVENT = "netlab:session-expired";

let refreshing: Promise<boolean> | null = null;

/**
 * Get a new access token with the refresh token.  Concurrent callers share
 * one request (the backend rotates refresh tokens, so two parallel renewals
 * would invalidate each other).
 */
function refreshAccessToken(): Promise<boolean> {
  const refresh = typeof window === "undefined" ? null : localStorage.getItem(REFRESH_KEY);
  if (!refresh) return Promise.resolve(false);
  refreshing ??= (async () => {
    try {
      const res = await fetch(`${BASE_URL}/auth/token/refresh/`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh }),
      });
      if (!res.ok) return false;
      const data = (await res.json()) as { access: string; refresh?: string };
      localStorage.setItem(TOKEN_KEY, data.access);
      if (data.refresh) localStorage.setItem(REFRESH_KEY, data.refresh);
      return true;
    } catch {
      return false;
    } finally {
      refreshing = null;
    }
  })();
  return refreshing;
}

export async function apiFetch<T>(
  path: string,
  options: FetchOptions = {}
): Promise<T> {
  const { authenticated = true, headers: extraHeaders, ...rest } = options;

  const send = () => {
    const headers: Record<string, string> = {
      // A FormData body (file upload) sets its own multipart Content-Type.
      ...(rest.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(extraHeaders as Record<string, string> | undefined),
    };
    const token = authenticated ? getAccessToken() : null;
    if (token) headers["Authorization"] = `Bearer ${token}`;
    return fetch(`${BASE_URL}${path}`, { ...rest, headers });
  };

  let response = await send();
  if (response.status === 401 && authenticated && getAccessToken()) {
    if (await refreshAccessToken()) {
      response = await send();
    } else {
      clearTokens();
      window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT));
    }
  }

  if (!response.ok) {
    const errorBody = (await response.json().catch(() => ({
      error: { code: "unknown", message: response.statusText },
    }))) as APIError;
    throw errorBody;
  }

  // 204 No Content
  if (response.status === 204) {
    return undefined as T;
  }

  return response.json() as Promise<T>;
}

// ── Auth endpoints ───────────────────────────────────────────────────────────

export async function login(
  email: string,
  password: string
): Promise<AuthTokens> {
  return apiFetch<AuthTokens>("/auth/token/", {
    method: "POST",
    body: JSON.stringify({ email, password }),
    authenticated: false,
  });
}

export async function register(data: {
  email: string;
  first_name: string;
  last_name: string;
  password: string;
  password_confirm: string;
}): Promise<User> {
  return apiFetch<User>("/auth/register/", {
    method: "POST",
    body: JSON.stringify(data),
    authenticated: false,
  });
}

export async function getMe(): Promise<User> {
  return apiFetch<User>("/auth/me/");
}

/** Fields a user may change on their own account. */
export interface ProfileChanges {
  first_name?: string;
  last_name?: string;
  timezone?: string;
  bio?: string;
  /** Lab canvas options: only the ones that change. */
  workspace?: Partial<WorkspacePrefs>;
}

export async function updateMe(changes: ProfileChanges): Promise<User> {
  return apiFetch<User>("/auth/me/", {
    method: "PATCH",
    body: JSON.stringify(changes),
  });
}

/**
 * Change the signed-in user's password.  The API revokes every earlier
 * token and returns a new pair for this browser.
 */
export async function changePassword(
  current_password: string,
  new_password: string
): Promise<AuthTokens> {
  return apiFetch<AuthTokens>("/auth/password/", {
    method: "POST",
    body: JSON.stringify({ current_password, new_password }),
  });
}
