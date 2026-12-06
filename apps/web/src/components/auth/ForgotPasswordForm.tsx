"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRight, MailCheck } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { requestPasswordReset } from "@/lib/account-links-api";
import type { APIError } from "@/types/api";

/** Ask for a password-reset link.  Says the same whether or not the account exists. */
export function ForgotPasswordForm() {
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [sent, setSent] = useState(false);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!email.trim()) {
      setError("Enter the email you sign in with.");
      return;
    }
    setError(null);
    setLoading(true);
    try {
      await requestPasswordReset(email.trim());
      setSent(true);
    } catch (err) {
      const apiErr = err as APIError;
      setError(apiErr?.error?.code === "rate_limit_exceeded"
        ? "Too many requests. Wait a while before asking again."
        : apiErr?.error?.detail?.email?.[0] ?? apiErr?.error?.message ?? "Could not reach the server. Try again in a moment.");
    } finally {
      setLoading(false);
    }
  }

  if (sent) {
    return (
      <div role="status" className="space-y-4 text-sm text-fg">
        <div className="flex items-start gap-3 rounded-md border border-line bg-overlay px-3 py-3">
          <MailCheck size={18} aria-hidden="true" className="mt-0.5 shrink-0 text-accent" />
          <p>
            If <strong>{email.trim()}</strong> belongs to an account, a link to choose a new password
            is on its way. It works once and expires in an hour.
          </p>
        </div>
        <p className="text-fg-muted">
          Nothing arrived? Check your spam folder, or ask an administrator.
        </p>
        <Link href="/login" className="inline-block font-medium text-accent hover:underline">Back to sign in</Link>
      </div>
    );
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      {error && (
        <div role="alert" className="rounded-md border border-danger/25 bg-danger/10 px-3 py-2.5 text-sm text-danger">
          {error}
        </div>
      )}
      <Input label="Email" id="email" type="email" autoComplete="email" inputMode="email"
        value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@example.com" required />
      <Button type="submit" loading={loading} className="w-full group">
        Email me a reset link
        <ArrowRight size={14} aria-hidden="true" className="transition-transform group-hover:translate-x-0.5" />
      </Button>
    </form>
  );
}
