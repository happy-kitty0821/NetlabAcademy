/**
 * Administrator email page (/api/v1/mail/): how email is set up, the mail
 * server saved in the database (used instead of the API's .env while it is
 * on), a test email, emailing users, and the delivery log.
 */

import { apiFetch } from "./api";
import type { Role } from "@/types/api";

export type EmailKind = "invite" | "password_reset" | "test" | "message" | "credentials";
export type EmailStatus = "queued" | "sent" | "failed";
export type SmtpSecurity = "starttls" | "ssl" | "none";

/** The mail set-up in the API's .env (no secrets). */
export interface EnvMailSettings {
  mode: "smtp" | "console" | "memory" | "other";
  configured: boolean;
  backend: string;
  host: string;
  port: number | null;
  username: string;
  use_tls: boolean;
  use_ssl: boolean;
  from_email: string;
}

/** The server saved on the Email page (never its password). */
export interface SavedMailServer {
  enabled: boolean;
  host: string;
  port: number;
  username: string;
  has_password: boolean;
  /** Saved under another SECRET_KEY: it has to be entered again. */
  password_unreadable: boolean;
  security: SmtpSecurity;
  from_email: string;
  updated_at: string;
  updated_by: string;
}

/** What email goes through now, plus the saved server and .env. */
export interface MailSettings extends EnvMailSettings {
  /** "database": the server saved on this page; "env": the API's .env. */
  source: "database" | "env";
  frontend_url: string;
  saved: SavedMailServer | null;
  env: EnvMailSettings;
}

export interface SentEmail {
  id: string;
  kind: EmailKind;
  to: string;
  subject: string;
  status: EmailStatus;
  error: string;
  created_at: string;
  sent_at: string | null;
}

export function getMailStatus(): Promise<{ settings: MailSettings; recent: SentEmail[] }> {
  return apiFetch("/mail/");
}

export function sendTestEmail(to?: string): Promise<SentEmail> {
  return apiFetch("/mail/test/", { method: "POST", body: JSON.stringify(to ? { to } : {}) });
}

export interface MailServerInput {
  enabled: boolean;
  host: string;
  port: number;
  username: string;
  /** Leave out to keep the saved password; "" for none. */
  password?: string;
  security: SmtpSecurity;
  from_email: string;
}

export function saveMailServer(server: MailServerInput): Promise<MailSettings> {
  return apiFetch("/mail/server/", { method: "PUT", body: JSON.stringify(server) });
}

/** Forget the saved server: email goes through the API's .env again. */
export function forgetMailServer(): Promise<MailSettings> {
  return apiFetch("/mail/server/", { method: "DELETE" });
}

export type Audience =
  | { audience: "users"; user_ids: string[] }
  | { audience: "everyone" }
  | { audience: "role"; role: Role }
  | { audience: "course"; course_id: string };

export interface SendResult {
  /** Active accounts it goes (went) to. */
  recipients: number;
  /** Chosen accounts that aren't active, so get nothing. */
  left_out: number;
  /** The first few addresses. */
  sample: string[];
  queued?: number;
  sent?: number;
  failed?: number;
}

/** Email a message to users; replies go to you.  ``dryRun`` only counts them. */
export function sendToUsers(subject: string, message: string, audience: Audience, dryRun = false): Promise<SendResult> {
  return apiFetch("/mail/send/", {
    method: "POST",
    body: JSON.stringify({ subject, message, ...audience, dry_run: dryRun }),
  });
}
