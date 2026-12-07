"use client";

/**
 * The SMTP server saved in the database (admin Email page).  While it is
 * saved and turned on, email goes through it instead of the API's .env;
 * turned off or forgotten, the .env settings apply again.  The password is
 * stored encrypted and never sent back: leave the field empty to keep it.
 */

import { useState } from "react";
import { Database, FileCog, Save, Server, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { FIELD, LABEL } from "@/components/courses/CourseDialogs";
import {
  forgetMailServer, saveMailServer, type MailSettings, type SmtpSecurity,
} from "@/lib/mail-api";
import { errorText, fieldErrors } from "@/lib/users-api";

const SECURITY: { value: SmtpSecurity; label: string; port: number }[] = [
  { value: "starttls", label: "STARTTLS (usually port 587)", port: 587 },
  { value: "ssl", label: "SSL/TLS (usually port 465)", port: 465 },
  { value: "none", label: "None (usually port 25)", port: 25 },
];

function initialForm(settings: MailSettings) {
  const saved = settings.saved;
  if (saved) {
    return {
      enabled: saved.enabled, host: saved.host, port: String(saved.port), username: saved.username,
      security: saved.security, from_email: saved.from_email,
    };
  }
  // Start from .env when it has an SMTP server, so moving it here is easy.
  const env = settings.env;
  const smtp = env.mode === "smtp";
  return {
    enabled: true,
    host: smtp ? env.host : "",
    port: String(smtp && env.port ? env.port : 587),
    username: smtp ? env.username : "",
    security: (smtp ? (env.use_ssl ? "ssl" : env.use_tls ? "starttls" : "none") : "starttls") as SmtpSecurity,
    from_email: "",
  };
}

export function MailServerForm({ settings, onSaved }: {
  settings: MailSettings;
  onSaved: (settings: MailSettings) => void;
}) {
  const confirm = useConfirm();
  const saved = settings.saved;
  const [form, setForm] = useState(() => initialForm(settings));
  const [password, setPassword] = useState("");
  const [noPassword, setNoPassword] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<"save" | "forget" | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const set = (key: keyof typeof form) =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
      const value = e.target.type === "checkbox" ? (e.target as HTMLInputElement).checked : e.target.value;
      setForm((f) => {
        const next = { ...f, [key]: value };
        // Switching encryption moves a port that was the old default to the new one.
        if (key === "security") {
          const before = SECURITY.find((s) => s.value === f.security)?.port;
          const after = SECURITY.find((s) => s.value === value)?.port;
          if (after && (f.port === "" || Number(f.port) === before)) next.port = String(after);
        }
        return next;
      });
      setErrors({});
      setDone(null);
    };

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (!form.host.trim()) { setErrors({ host: "Enter the mail server's name, e.g. smtp.example.com." }); return; }
    setBusy("save");
    setErrors({});
    setDone(null);
    try {
      const next = await saveMailServer({
        enabled: form.enabled, host: form.host.trim(), port: Number(form.port) || 0,
        username: form.username.trim(), security: form.security, from_email: form.from_email.trim(),
        ...(noPassword ? { password: "" } : password ? { password } : {}),
      });
      setPassword("");
      setNoPassword(false);
      onSaved(next);
      setDone(form.enabled
        ? "Saved. Email now goes through this server: send a test email to check it."
        : "Saved, but turned off: email still goes through the API's .env.");
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
    } finally {
      setBusy(null);
    }
  }

  async function forget() {
    const ok = await confirm({
      title: "Forget the saved mail server?",
      message: "Email goes through the mail server in the API's .env again. The saved password is deleted.",
      confirmLabel: "Forget it",
      tone: "warning",
      from: { label: saved ? saved.host : "Saved server", icon: Database },
      to: { label: ".env", icon: FileCog },
    });
    if (!ok) return;
    setBusy("forget");
    setDone(null);
    try {
      const next = await forgetMailServer();
      onSaved(next);
      setForm(initialForm(next));
      setPassword("");
      setDone("Forgotten. Email goes through the API's .env again.");
    } catch (err) {
      setErrors({ form: errorText(err) });
    } finally {
      setBusy(null);
    }
  }

  const err = (key: string) => errors[key] && <span role="alert" className="text-xs text-danger">{errors[key]}</span>;

  return (
    <Card>
      <CardHeader>
        <h2 className="flex items-center gap-1.5 text-sm font-semibold text-fg">
          <Server size={14} className="text-fg-muted" aria-hidden="true" /> Mail server
        </h2>
        <p className="mt-0.5 text-xs text-fg-muted">
          Saved here, it is used instead of the API&apos;s .env file, with no restart. Without one (or turned off),
          the .env settings apply. The password is stored encrypted with the API&apos;s SECRET_KEY and never shown.
        </p>
      </CardHeader>
      <CardBody>
        <form onSubmit={save} noValidate className="space-y-3">
          {saved?.password_unreadable && (
            <div role="alert" className="rounded-md border border-warn/25 bg-warn/10 px-3 py-2 text-xs text-fg">
              The saved password can&apos;t be read any more (the API&apos;s SECRET_KEY changed). Enter it again and save.
            </div>
          )}
          <label className="flex items-start gap-2 text-sm text-fg">
            <input type="checkbox" className="mt-0.5" checked={form.enabled} onChange={set("enabled")} />
            <span>
              Send email through this server
              <span className="block text-xs text-fg-muted">Turn off to go back to the .env settings and keep these for later.</span>
            </span>
          </label>
          <div className="grid gap-3 sm:grid-cols-[1fr_7rem]">
            <label className="flex flex-col gap-1">
              <span className={LABEL}>Server</span>
              <input value={form.host} onChange={set("host")} placeholder="smtp.example.com" className={FIELD}
                aria-invalid={!!errors.host} autoComplete="off" />
              {err("host")}
            </label>
            <label className="flex flex-col gap-1">
              <span className={LABEL}>Port</span>
              <input type="number" min={1} max={65535} value={form.port} onChange={set("port")}
                className={FIELD + " tabular-nums"} aria-invalid={!!errors.port} />
              {err("port")}
            </label>
          </div>
          <label className="flex flex-col gap-1">
            <span className={LABEL}>Encryption</span>
            <select value={form.security} onChange={set("security")} className={FIELD}>
              {SECURITY.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
            </select>
            {err("security")}
          </label>
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1">
              <span className={LABEL}>Username <span className="font-normal normal-case">(optional)</span></span>
              <input value={form.username} onChange={set("username")} className={FIELD} autoComplete="off"
                aria-invalid={!!errors.username} />
              {err("username")}
            </label>
            <label className="flex flex-col gap-1">
              <span className={LABEL}>Password</span>
              <input type="password" value={password} disabled={noPassword} autoComplete="new-password"
                onChange={(e) => { setPassword(e.target.value); setErrors({}); setDone(null); }}
                placeholder={saved?.has_password && !saved.password_unreadable ? "Saved: leave empty to keep it" : ""}
                className={FIELD} aria-invalid={!!errors.password} />
              {saved?.has_password && (
                <span className="flex items-center gap-1.5 text-[11px] text-fg-muted">
                  <input type="checkbox" checked={noPassword}
                    onChange={(e) => { setNoPassword(e.target.checked); setPassword(""); }} />
                  Remove the saved password
                </span>
              )}
              {err("password")}
            </label>
          </div>
          <label className="flex flex-col gap-1">
            <span className={LABEL}>From <span className="font-normal normal-case">(optional)</span></span>
            <input value={form.from_email} onChange={set("from_email")} className={FIELD}
              placeholder={`${settings.env.from_email} (from .env)`} aria-invalid={!!errors.from_email} />
            <span className="text-[11px] text-fg-muted">An address, or a name and address: NetLab Academy &lt;noreply@example.com&gt;.</span>
            {err("from_email")}
          </label>

          {errors.form && <p role="alert" className="text-sm text-danger">{errors.form}</p>}
          {done && <p role="status" className="text-sm text-ok">{done}</p>}
          <div className="flex flex-wrap items-center justify-end gap-2">
            {saved && (
              <span className="mr-auto text-xs text-fg-muted">
                Saved {new Date(saved.updated_at).toLocaleString()}{saved.updated_by ? ` by ${saved.updated_by}` : ""}
              </span>
            )}
            {saved && (
              <Button type="button" variant="secondary" disabled={busy !== null} onClick={() => void forget()}>
                <Trash2 size={14} aria-hidden="true" /> Use .env instead
              </Button>
            )}
            <Button type="submit" loading={busy === "save"} disabled={busy !== null}>
              <Save size={14} aria-hidden="true" /> Save
            </Button>
          </div>
        </form>
      </CardBody>
    </Card>
  );
}
