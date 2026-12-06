"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowRight, CircleAlert } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Input } from "@/components/ui/Input";
import { checkAccountLink, setPasswordWithLink, type LinkInfo, type LinkPurpose } from "@/lib/account-links-api";
import type { APIError } from "@/types/api";

function linkError(err: unknown): string {
  const apiErr = err as APIError;
  if (apiErr?.error?.code === "rate_limit_exceeded") return "Too many attempts. Wait a while and try again.";
  return apiErr?.error?.detail?.token?.[0] ?? "This link is not valid.";
}

/**
 * The page an emailed link opens (?token=…): an invitation (set a password
 * and activate the account) or a password reset (choose a new password).
 */
export function SetPasswordForm({ purpose }: { purpose: LinkPurpose }) {
  const router = useRouter();
  const token = useSearchParams().get("token") ?? "";
  const [info, setInfo] = useState<LinkInfo | null>(null);
  const [linkProblem, setLinkProblem] = useState<string | null>(null);
  const [password, setPassword] = useState("");
  const [confirm, setConfirm] = useState("");
  const [errors, setErrors] = useState<{ password?: string; confirm?: string; form?: string }>({});
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!token) {
      setLinkProblem("This link is missing its code. Open it again from the email.");
      return;
    }
    checkAccountLink(token)
      .then((found) => {
        if (found.purpose !== purpose) setLinkProblem("This link is for a different page. Open it again from the email.");
        else setInfo(found);
      })
      .catch((err) => setLinkProblem(linkError(err)));
  }, [token, purpose]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (password !== confirm) {
      setErrors({ confirm: "The passwords do not match." });
      return;
    }
    setErrors({});
    setLoading(true);
    try {
      await setPasswordWithLink(token, password);
      router.push(`/login?${purpose === "invite" ? "activated" : "reset"}=1`);
    } catch (err) {
      const detail = (err as APIError)?.error?.detail;
      if (detail?.password) setErrors({ password: detail.password.join(" ") });
      else setLinkProblem(linkError(err));
      setLoading(false);
    }
  }

  if (linkProblem) {
    return (
      <div className="space-y-4 text-sm">
        <div role="alert" className="flex items-start gap-3 rounded-md border border-danger/25 bg-danger/10 px-3 py-3 text-danger">
          <CircleAlert size={18} aria-hidden="true" className="mt-0.5 shrink-0" />
          <p>{linkProblem}</p>
        </div>
        <p className="text-fg-muted">
          {purpose === "invite"
            ? "Ask an administrator to send the invitation again."
            : <>You can <Link href="/forgot-password" className="font-medium text-accent hover:underline">ask for a new reset link</Link>.</>}
        </p>
      </div>
    );
  }

  if (!info) {
    return <p role="status" className="text-sm text-fg-muted">Checking the link…</p>;
  }

  return (
    <form onSubmit={submit} noValidate className="flex flex-col gap-4">
      <p className="text-sm text-fg">
        {purpose === "invite" ? "Welcome" : "Hello"}{info.first_name ? `, ${info.first_name}` : ""}.
        You sign in as <strong>{info.email}</strong>.
      </p>
      {/* Lets password managers save the new password against the right account. */}
      <input type="email" autoComplete="username" value={info.email} readOnly hidden />
      <Input label={purpose === "invite" ? "Password" : "New password"} id="password" type="password"
        autoComplete="new-password" value={password} onChange={(e) => setPassword(e.target.value)}
        error={errors.password} hint="At least 8 characters, not too common." required />
      <Input label="Confirm password" id="password_confirm" type="password" autoComplete="new-password"
        value={confirm} onChange={(e) => setConfirm(e.target.value)} error={errors.confirm} required />
      <Button type="submit" loading={loading} className="w-full group">
        {purpose === "invite" ? "Activate my account" : "Save new password"}
        <ArrowRight size={14} aria-hidden="true" className="transition-transform group-hover:translate-x-0.5" />
      </Button>
    </form>
  );
}
