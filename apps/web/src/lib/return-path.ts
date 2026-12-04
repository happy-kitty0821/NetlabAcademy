/**
 * Where to send someone after they sign in.
 *
 * Only course invite links (/courses/join?code=…) are remembered, so a
 * student who opens one while signed out lands back on it, code filled in.
 * Kept in sessionStorage rather than the URL so it can't be used to send
 * people to another site.
 */

const KEY = "netlab_return_to";

export function rememberInviteLink(): void {
  if (typeof window === "undefined") return;
  if (window.location.pathname === "/courses/join") {
    sessionStorage.setItem(KEY, window.location.pathname + window.location.search);
  }
}

/** The remembered path (cleared once read), or ``fallback``. */
export function takeReturnPath(fallback: string): string {
  if (typeof window === "undefined") return fallback;
  const path = sessionStorage.getItem(KEY);
  sessionStorage.removeItem(KEY);
  return path && path.startsWith("/") && !path.startsWith("//") ? path : fallback;
}
