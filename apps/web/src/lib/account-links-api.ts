/**
 * Emailed account links (no sign-in needed): forgot password, and the
 * invitation / password-reset link pages.  See apps.accounts.tokens.
 */

import { apiFetch } from "./api";

export type LinkPurpose = "invite" | "password_reset";

export interface LinkInfo {
  purpose: LinkPurpose;
  email: string;
  first_name: string;
}

/** Ask for a reset link; the answer is the same whether or not the account exists. */
export function requestPasswordReset(email: string): Promise<{ detail: string }> {
  return apiFetch("/auth/password-reset/", {
    method: "POST", authenticated: false, body: JSON.stringify({ email }),
  });
}

/** What an emailed link is for (400 when used or expired). */
export function checkAccountLink(token: string): Promise<LinkInfo> {
  return apiFetch("/auth/account-link/", {
    method: "POST", authenticated: false, body: JSON.stringify({ token }),
  });
}

/** Set the password through an emailed link (an invitation also activates the account). */
export function setPasswordWithLink(token: string, password: string): Promise<{ email: string }> {
  return apiFetch("/auth/account-link/password/", {
    method: "POST", authenticated: false, body: JSON.stringify({ token, password }),
  });
}
