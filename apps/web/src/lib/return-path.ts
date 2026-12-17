/**
 * Where to send someone after they sign in.
 *
 * Course invite links (/courses/join?code=…) and links to an assignment or
 * exam are remembered, so a student who opens one while signed out lands
 * back on it.  The API still decides whether they may see it.
 * Kept in sessionStorage rather than the URL so it can't be used to send
 * people to another site.
 */

const KEY = "netlab_return_to";

const SHARED = /^\/courses\/[0-9a-f-]{36}\/(assignments|exams)\/[0-9a-f-]{36}\/?$/i;

/**
 * ``wasSignedIn``: they signed out on this page, rather than opening it
 * signed out.  The next person to sign in on a shared computer shouldn't
 * land on the last one's assignment.
 */
export function rememberLink(wasSignedIn: boolean): void {
  if (typeof window === "undefined") return;
  const path = window.location.pathname;
  if (path === "/courses/join" || (!wasSignedIn && SHARED.test(path))) {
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
