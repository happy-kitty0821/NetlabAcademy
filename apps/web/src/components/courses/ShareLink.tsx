"use client";

/**
 * Sharing an assignment or exam by its link.
 *
 * The link is the page's own address and opens nothing by itself: the API
 * gives the page only to active accounts enrolled in its course, and answers
 * everyone else with "not found", which ``CantOpen`` explains.
 */

import { useState } from "react";
import { Check, Link2, Lock } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useAuth } from "@/lib/auth-context";

/** Browsers only offer ``navigator.clipboard`` over HTTPS and on localhost. */
async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    const box = document.createElement("textarea");
    box.value = text;
    box.style.position = "fixed";
    box.style.opacity = "0";
    document.body.appendChild(box);
    box.select();
    try {
      return document.execCommand("copy");
    } catch {
      return false;
    } finally {
      box.remove();
    }
  }
}

export function CopyLinkButton({ path }: { path: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    const link = window.location.origin + path;
    if (await copyText(link)) {
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } else {
      window.prompt("Copy this link:", link);
    }
  }

  return (
    <Button size="sm" variant="secondary" data-ripple onClick={() => void copy()}
      title="Only students enrolled in this course can open it">
      {copied ? <Check size={13} aria-hidden="true" /> : <Link2 size={13} aria-hidden="true" />}
      <span aria-live="polite">{copied ? "Copied" : "Copy link"}</span>
    </Button>
  );
}

/** Instead of an assignment or exam the API wouldn't give this person. */
export function CantOpen({ what }: { what: "assignment" | "exam" }) {
  const { user } = useAuth();
  return (
    <div className="mx-auto flex max-w-md flex-col items-center gap-3 px-4 py-16 text-center">
      <span className="inline-flex size-11 items-center justify-center rounded-full bg-overlay text-fg-subtle">
        <Lock size={20} aria-hidden="true" />
      </span>
      <h1 className="text-base font-semibold text-fg">You can&apos;t open this {what}</h1>
      <p className="text-sm text-fg-muted">
        Only students enrolled in its course can. If you should be in the course, ask your instructor to add you or
        for a join code. It may also have been deleted or not be published yet.
      </p>
      {user && (
        <p className="max-w-full break-words text-xs text-fg-muted">
          You&apos;re signed in as <span className="font-medium text-fg">{user.email}</span>.
        </p>
      )}
      <div className="flex flex-wrap justify-center gap-2">
        <Button as="a" size="sm" href="/courses" data-ripple>My courses</Button>
        {user?.role === "student" && (
          <Button as="a" size="sm" variant="secondary" href="/courses/join" data-ripple>Join a course</Button>
        )}
      </div>
    </div>
  );
}
