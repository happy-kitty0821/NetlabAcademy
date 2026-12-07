"use client";

/**
 * Administrator email page: how the API sends email, the mail server saved
 * here (used instead of the API's .env while it is on; its password is
 * stored encrypted and never shown), a test email, emailing users, and the
 * recent delivery log.
 */

import { useCallback, useEffect, useState } from "react";
import { Mail, RefreshCw, Send, ShieldAlert } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { useAuth } from "@/lib/auth-context";
import { listEveryCourse, type Course } from "@/lib/courses-api";
import { getMailStatus, sendTestEmail, type EmailKind, type MailSettings, type SentEmail } from "@/lib/mail-api";
import { errorText } from "@/lib/users-api";
import { ComposeEmail } from "./ComposeEmail";
import { MailServerForm } from "./MailServerForm";

const KIND_LABELS: Record<EmailKind, string> = {
  invite: "Invitation",
  password_reset: "Password reset",
  test: "Test",
  message: "Message",
  credentials: "Sign-in details",
};

const MODE_LABELS: Record<MailSettings["mode"], string> = {
  smtp: "SMTP server",
  console: "Console (not sent)",
  memory: "In memory (tests)",
  other: "Custom backend",
};

function formatTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

function StatusBadge({ status }: { status: SentEmail["status"] }) {
  const tone =
    status === "sent" ? "border-ok/25 bg-ok/10 text-ok"
    : status === "failed" ? "border-danger/25 bg-danger/10 text-danger"
    : "border-line bg-overlay text-fg-muted";
  const label = status === "sent" ? "Sent" : status === "failed" ? "Failed" : "Sending";
  return <span className={"rounded-full border px-2 py-0.5 text-[11px] font-medium " + tone}>{label}</span>;
}

function SettingRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5 sm:flex-row sm:gap-4">
      <dt className="text-xs font-medium uppercase tracking-wide text-fg-muted sm:w-36 sm:shrink-0 sm:pt-0.5">{label}</dt>
      <dd className="text-sm text-fg break-all">{children}</dd>
    </div>
  );
}

export function EmailAdmin() {
  const { user, isLoading: authLoading } = useAuth();
  const isAdmin = user?.role === "admin";
  const [settings, setSettings] = useState<MailSettings | null>(null);
  const [recent, setRecent] = useState<SentEmail[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [to, setTo] = useState("");
  const [sending, setSending] = useState(false);
  const [result, setResult] = useState<{ kind: "ok" | "error"; text: string } | null>(null);
  const [composing, setComposing] = useState(false);
  const [courses, setCourses] = useState<Course[]>([]);
  const [sentNotice, setSentNotice] = useState<{ kind: "ok" | "error"; text: string } | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const data = await getMailStatus();
      setSettings(data.settings);
      setRecent(data.recent);
    } catch (err) {
      setLoadError(errorText(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isAdmin) void load();
  }, [isAdmin, load]);

  function compose() {
    setSentNotice(null);
    setComposing(true);
    if (courses.length === 0) listEveryCourse().then(setCourses).catch(() => setCourses([]));
  }

  async function sendTest(e: React.FormEvent) {
    e.preventDefault();
    setSending(true);
    setResult(null);
    try {
      const sent = await sendTestEmail(to.trim() || undefined);
      setResult(
        sent.status === "failed"
          ? { kind: "error", text: `The test email to ${sent.to} failed: ${sent.error}` }
          : { kind: "ok", text: `Test email sent to ${sent.to}.` },
      );
      void load();
    } catch (err) {
      setResult({ kind: "error", text: errorText(err) });
    } finally {
      setSending(false);
    }
  }

  if (authLoading) return null;

  if (!isAdmin) {
    return (
      <Card>
        <CardBody>
          <div className="flex flex-col items-center gap-2 py-10 text-center">
            <ShieldAlert size={20} className="text-warn" aria-hidden="true" />
            <p className="text-sm font-medium text-fg">Administrator access required</p>
            <p className="text-xs text-fg-muted">Only platform administrators can see the email settings.</p>
          </div>
        </CardBody>
      </Card>
    );
  }

  return (
    <div className="space-y-4 pb-16">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-fg">Email</h1>
          <p className="mt-1 text-sm text-fg-muted">
            Invitations, password resets and messages to users are sent from here, through the mail server
            saved below or, without one, the one in the API&apos;s .env file.
          </p>
        </div>
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="secondary" onClick={() => void load()} disabled={loading} aria-label="Refresh">
            <RefreshCw size={14} aria-hidden="true" /> Refresh
          </Button>
          <Button onClick={compose}>
            <Mail size={14} aria-hidden="true" /> Email users
          </Button>
        </div>
      </div>

      {sentNotice && (
        <div role={sentNotice.kind === "error" ? "alert" : "status"}
          className={"rounded-md border px-3 py-2.5 text-sm " +
            (sentNotice.kind === "error" ? "border-danger/25 bg-danger/10 text-danger" : "border-ok/25 bg-ok/10 text-ok")}>
          {sentNotice.text}
        </div>
      )}

      {loadError && (
        <div role="alert" className="rounded-md border border-danger/25 bg-danger/10 px-3 py-2.5 text-sm text-danger">
          Could not load the email settings: {loadError}
        </div>
      )}

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <h2 className="text-sm font-semibold text-fg">Set-up</h2>
          </CardHeader>
          <CardBody>
            {!settings ? (
              <p className="text-sm text-fg-muted">{loading ? "Loading…" : "—"}</p>
            ) : (
              <div className="space-y-3">
                {!settings.configured && (
                  <div className="rounded-md border border-warn/25 bg-warn/10 px-3 py-2.5 text-sm text-fg">
                    {settings.mode === "console"
                      ? "Emails are not being delivered: they are printed in the API's console. "
                      : "Email delivery is not set up. "}
                    Save a mail server below, or set <code className="text-xs">EMAIL_BACKEND</code>,{" "}
                    <code className="text-xs">EMAIL_HOST</code> and the related values in the API&apos;s .env and restart it.
                  </div>
                )}
                <dl className="space-y-2.5">
                  <SettingRow label="Settings from">
                    {settings.source === "database" ? "The mail server saved on this page" : "The API's .env file"}
                  </SettingRow>
                  <SettingRow label="Delivery">{MODE_LABELS[settings.mode]}</SettingRow>
                  {settings.mode === "smtp" && (
                    <>
                      <SettingRow label="Server">{settings.host || "—"}{settings.port ? `:${settings.port}` : ""}</SettingRow>
                      {settings.username && <SettingRow label="Sign in as">{settings.username}</SettingRow>}
                      <SettingRow label="Encryption">{settings.use_ssl ? "SSL/TLS" : settings.use_tls ? "STARTTLS" : "None"}</SettingRow>
                    </>
                  )}
                  <SettingRow label="From">{settings.from_email || "—"}</SettingRow>
                  <SettingRow label="Links open">{settings.frontend_url}</SettingRow>
                </dl>
              </div>
            )}
          </CardBody>
        </Card>

        <Card>
          <CardHeader>
            <h2 className="text-sm font-semibold text-fg">Send a test email</h2>
          </CardHeader>
          <CardBody>
            <form onSubmit={sendTest} className="space-y-3" noValidate>
              <Input
                label="To" id="test-email-to" type="email" value={to}
                onChange={(e) => setTo(e.target.value)}
                placeholder={user?.email ?? ""}
                hint="Leave empty to send it to yourself."
              />
              {result && (
                <p role={result.kind === "error" ? "alert" : "status"}
                  className={"text-sm " + (result.kind === "error" ? "text-danger" : "text-ok")}>
                  {result.text}
                </p>
              )}
              <div className="flex justify-end">
                <Button type="submit" loading={sending} disabled={sending}>
                  <Send size={14} aria-hidden="true" /> Send test
                </Button>
              </div>
            </form>
          </CardBody>
        </Card>
      </div>

      {settings && (
        <MailServerForm settings={settings} onSaved={(next) => { setSettings(next); setResult(null); }} />
      )}

      <Card>
        <CardHeader>
          <h2 className="text-sm font-semibold text-fg">Recent emails</h2>
          <p className="mt-0.5 text-xs text-fg-muted">The last 50. Email text is not kept: some of it contains sign-in links.</p>
        </CardHeader>
        <CardBody>
          {recent.length === 0 ? (
            <p className="py-6 text-center text-sm text-fg-muted">{loading ? "Loading…" : "No emails sent yet."}</p>
          ) : (
            <div className="-mx-5 overflow-x-auto px-5">
              <table className="w-full min-w-[680px] text-sm">
                <thead>
                  <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-fg-muted">
                    <th className="py-2 pr-3 font-medium">Type</th>
                    <th className="py-2 pr-3 font-medium">To</th>
                    <th className="py-2 pr-3 font-medium">Subject</th>
                    <th className="py-2 pr-3 font-medium">Status</th>
                    <th className="py-2 font-medium">Time</th>
                  </tr>
                </thead>
                <tbody>
                  {recent.map((m) => (
                    <tr key={m.id} className="border-b border-line last:border-0 align-top">
                      <td className="py-2.5 pr-3 whitespace-nowrap text-fg">{KIND_LABELS[m.kind] ?? m.kind}</td>
                      <td className="py-2.5 pr-3 text-fg-muted break-all">{m.to}</td>
                      <td className="py-2.5 pr-3 text-fg-muted break-words">{m.subject}</td>
                      <td className="py-2.5 pr-3">
                        <StatusBadge status={m.status} />
                        {m.error && <div className="mt-1 max-w-xs text-xs text-danger break-words">{m.error}</div>}
                      </td>
                      <td className="py-2.5 whitespace-nowrap text-fg-muted">{formatTime(m.created_at)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardBody>
      </Card>

      {composing && (
        <ComposeEmail courses={courses} onClose={() => setComposing(false)}
          onSent={(res) => {
            setComposing(false);
            const who = `${res.recipients} ${res.recipients === 1 ? "person" : "people"}`;
            setSentNotice(res.failed
              ? { kind: "error", text: `Emailed ${who}; ${res.failed} could not be sent (see below).` }
              : { kind: "ok", text: `Emailed ${who}.` + (res.left_out ? ` ${res.left_out} left out (not active).` : "") });
            void load();
          }} />
      )}
    </div>
  );
}
