"use client";

/**
 * Change someone's sign-in details (admins): a new email, a new password
 * (typed or generated, shown so it can be passed on), or a password reset
 * link emailed to them.  A new password signs them out everywhere.
 */

import { useState } from "react";
import { Copy, Eye, EyeOff, KeyRound, RefreshCw, Send } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { changeCredentials, errorText, fieldErrors, sendResetLink } from "@/lib/users-api";
import type { AdminUser } from "@/types/api";

/** 16 characters from an unambiguous alphabet, from the browser's secure random source. */
function generatePassword(): string {
  const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789-_!";
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (b) => alphabet[b % alphabet.length]).join("");
}

export function CredentialsDialog({ user, self, onClose, onSaved, onLinkSent }: {
  user: AdminUser;
  /** The signed-in administrator's own account: email only. */
  self: boolean;
  onClose: () => void;
  onSaved: (user: AdminUser, notified: string[], passwordChanged: boolean) => void;
  onLinkSent: (status: "queued" | "sent" | "failed") => void;
}) {
  const [email, setEmail] = useState(user.email);
  const [password, setPassword] = useState("");
  const [show, setShow] = useState(false);
  const [copied, setCopied] = useState(false);
  const [notify, setNotify] = useState(true);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState<"save" | "link" | null>(null);

  const emailChanged = email.trim() !== user.email;
  const nothing = !emailChanged && !password;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (nothing) { setErrors({ form: "Enter a new email or a new password." }); return; }
    setBusy("save");
    setErrors({});
    try {
      const res = await changeCredentials(user.id, {
        ...(emailChanged ? { email: email.trim() } : {}),
        ...(password ? { password } : {}),
        notify,
      });
      const { notified, ...updated } = res;
      onSaved(updated, notified, !!password);
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
      setBusy(null);
    }
  }

  async function resetLink() {
    setBusy("link");
    setErrors({});
    try {
      onLinkSent((await sendResetLink(user.id)).email_status);
    } catch (err) {
      setErrors({ form: errorText(err) });
      setBusy(null);
    }
  }

  async function copy() {
    try {
      await navigator.clipboard.writeText(password);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      setShow(true);
    }
  }

  return (
    <DialogFrame wide title="Sign-in details" icon={KeyRound} onClose={onClose} onSubmit={submit}
      submit={
        <button type="submit" disabled={busy !== null || nothing}
          className="rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-[var(--text-inverse)] hover:bg-accent-strong disabled:opacity-50">
          {busy === "save" ? "Saving…" : "Save"}
        </button>
      }>
      <p className="text-xs text-fg-muted">
        {user.full_name ? <><span className="font-medium text-fg">{user.full_name}</span> · </> : null}
        {user.email} · {user.status}
      </p>

      <label className="flex flex-col gap-1">
        <span className={LABEL}>Sign-in email</span>
        <input type="email" value={email} autoComplete="off" className={FIELD} aria-invalid={!!errors.email}
          onChange={(e) => { setEmail(e.target.value); setErrors({}); }} />
        {errors.email && <span role="alert" className="text-xs text-danger">{errors.email}</span>}
      </label>

      {self ? (
        <p className="rounded-md bg-overlay px-3 py-2 text-xs text-fg-muted">
          Change your own password on your profile page.
        </p>
      ) : (
        <div className="flex flex-col gap-1">
          <label htmlFor="new-password" className={LABEL}>
            New password <span className="font-normal normal-case">(leave empty to keep it)</span>
          </label>
          <div className="flex gap-1.5">
            <input id="new-password" type={show ? "text" : "password"} value={password} autoComplete="new-password"
              className={FIELD + " font-mono"} aria-invalid={!!errors.password}
              onChange={(e) => { setPassword(e.target.value); setErrors({}); }} />
            <button type="button" onClick={() => setShow((v) => !v)} aria-label={show ? "Hide password" : "Show password"}
              className="rounded-md border border-line px-2 text-fg-muted hover:bg-overlay hover:text-fg">
              {show ? <EyeOff size={13} aria-hidden="true" /> : <Eye size={13} aria-hidden="true" />}
            </button>
            {password && (
              <button type="button" onClick={() => void copy()} aria-label="Copy password"
                className="rounded-md border border-line px-2 text-fg-muted hover:bg-overlay hover:text-fg">
                <Copy size={13} aria-hidden="true" />
              </button>
            )}
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[11px] text-fg-muted">
            <button type="button" className="flex items-center gap-1 text-accent hover:underline"
              onClick={() => { setPassword(generatePassword()); setShow(true); setErrors({}); }}>
              <RefreshCw size={11} aria-hidden="true" /> Generate one
            </button>
            {copied && <span className="text-ok">Copied</span>}
            <span>They&apos;re signed out everywhere. Pass it on yourself: it isn&apos;t emailed.</span>
          </div>
          {user.status === "invited" && password && (
            <span className="text-[11px] text-warn">This also activates the invited account; the invitation link stops working.</span>
          )}
          {errors.password && <span role="alert" className="text-xs text-danger">{errors.password}</span>}
        </div>
      )}

      <label className="flex items-start gap-2 text-xs text-fg">
        <input type="checkbox" className="mt-0.5" checked={notify} onChange={(e) => setNotify(e.target.checked)} />
        <span>
          Email them about the change
          <span className="block text-fg-muted">A new email is announced to both the old and the new address.</span>
        </span>
      </label>

      {!self && user.status === "active" && (
        <div className="flex flex-wrap items-center gap-2 border-t border-line pt-3 text-xs text-fg-muted">
          <span className="flex-1">Or let them choose a password themselves:</span>
          <button type="button" disabled={busy !== null} onClick={() => void resetLink()}
            className="inline-flex items-center gap-1 rounded-md border border-line px-2.5 py-1.5 font-medium text-fg hover:bg-overlay disabled:opacity-50">
            <Send size={12} aria-hidden="true" /> {busy === "link" ? "Sending…" : "Email a reset link"}
          </button>
        </div>
      )}
      {errors.form && <p role="alert" className="text-xs text-danger">{errors.form}</p>}
    </DialogFrame>
  );
}
