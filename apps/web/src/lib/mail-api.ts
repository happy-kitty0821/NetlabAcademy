/** Administrator email page: set-up, test email, delivery log (/api/v1/mail/). */

import { apiFetch } from "./api";

export type EmailKind = "invite" | "password_reset" | "test";
export type EmailStatus = "queued" | "sent" | "failed";

export interface MailSettings {
  mode: "smtp" | "console" | "memory" | "other";
  configured: boolean;
  backend: string;
  host: string;
  port: number | null;
  use_tls: boolean;
  from_email: string;
  frontend_url: string;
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
