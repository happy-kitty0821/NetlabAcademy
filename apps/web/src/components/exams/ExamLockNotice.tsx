"use client";

/**
 * What a student sees of an exam's locks: the rules before they start, how
 * many warnings they have, and each warning as it is given (useExamLock).
 */

import { useEffect, useRef } from "react";
import { ClipboardX, Lock, MonitorX, ShieldAlert, type LucideIcon } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { plural, type ExamLocks, type Violation } from "@/lib/exams-api";

export const hasLocks = (l: ExamLocks) => l.lock_copy || l.lock_tabs;

/** The locks as rules, for the student. */
export function lockRules(l: ExamLocks): [LucideIcon, string][] {
  return [
    ...(l.lock_tabs ? [[MonitorX, "Stay on the exam's page. Opening another tab, window or app, or reloading or closing the page, gives you a warning."] as [LucideIcon, string]] : []),
    ...(l.lock_copy ? [[ClipboardX, "Copying the questions and pasting text from elsewhere is blocked, and gives you a warning."] as [LucideIcon, string]] : []),
    [ShieldAlert, l.lock_limit === null ? "Your instructor sees every warning."
      : (l.lock_limit === 1 ? "The first warning submits your exam" : `At ${l.lock_limit} warnings your exam is submitted`)
        + " with the answers you have saved. Your instructor sees each one."],
  ];
}

/** In the exam's header: that it is locked, and the warnings so far. */
export function LockChip({ locks, count }: { locks: ExamLocks; count: number }) {
  if (!hasLocks(locks)) return null;
  const limit = locks.lock_limit;
  const last = limit !== null && count >= limit - 1;
  return (
    <span title={lockRules(locks).map(([, text]) => text).join("\n")}
      className={"inline-flex shrink-0 items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-xs font-medium tabular-nums " +
        (count === 0 ? "border-line bg-surface text-fg-muted" : last ? "border-danger/40 bg-danger/10 text-danger" : "border-warn/40 bg-warn/10 text-warn")}>
      {count ? <ShieldAlert size={13} aria-hidden="true" /> : <Lock size={12} aria-hidden="true" />}
      {count === 0 ? "Locked" : limit === null ? plural(count, "warning") : `${count} of ${limit} warnings`}
    </span>
  );
}

const WHAT: Record<Violation, [LucideIcon, string, string]> = {
  left: [MonitorX, "You left the exam", "Another tab, window or app was opened, or the page was left."],
  copy: [ClipboardX, "Copying is blocked", "The questions can't be copied in this exam."],
  paste: [ClipboardX, "Pasting is blocked", "Text from outside the exam can't be pasted. Type your answer instead."],
};

export function WarningDialog({ what, count, limit, onClose }: {
  what: Violation;
  count: number;
  limit: number | null;
  onClose: () => void;
}) {
  const [Icon, title, text] = WHAT[what];
  const left = limit === null ? null : Math.max(0, limit - count);
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const before = document.activeElement;
    panel.current?.querySelector("button")?.focus();
    return () => { if (before instanceof HTMLElement) before.focus({ preventScroll: true }); };
  }, []);

  return (
    <div role="presentation" className="confirm-backdrop fixed inset-0 z-[70] m-0! flex items-center justify-center bg-fg/60 p-4 backdrop-blur-sm">
      <div ref={panel} role="alertdialog" aria-modal="true" aria-labelledby="exam-warning-title" aria-describedby="exam-warning-text"
        // The one button is all there is to reach.
        onKeyDown={(e) => { if (e.key === "Tab") e.preventDefault(); }}
        className="confirm-panel w-full max-w-sm overflow-hidden rounded-xl border border-line bg-panel shadow-xl">
        <div className={"h-1 " + (left !== null && left <= 1 ? "bg-danger" : "bg-warn")} aria-hidden="true" />
        <div className="space-y-4 p-5 text-center">
          <span className={"mx-auto inline-flex size-12 items-center justify-center rounded-full " +
            (left !== null && left <= 1 ? "bg-danger/10 text-danger" : "bg-warn/10 text-warn")}>
            <Icon size={22} aria-hidden="true" />
          </span>
          <div>
            <h2 id="exam-warning-title" className="text-base font-semibold text-fg">{title}</h2>
            <p id="exam-warning-text" className="mt-1 text-sm text-fg-muted">
              {text}{" "}
              <b className="font-semibold text-fg">
                {left === null ? `This is warning ${count}. Your instructor sees it.`
                  : left === 1 ? `This is warning ${count} of ${limit}. The next one submits your exam.`
                  : `This is warning ${count} of ${limit}. At ${limit} your exam is submitted.`}
              </b>
            </p>
          </div>
          {limit !== null && limit <= 10 && (
            <div className="flex justify-center gap-1.5" aria-hidden="true">
              {Array.from({ length: limit }, (_, n) => (
                <span key={n} className={"h-1.5 w-6 rounded-full " + (n < count ? (left === 1 ? "bg-danger" : "bg-warn") : "bg-overlay")} />
              ))}
            </div>
          )}
          <Button data-ripple onClick={onClose} className="w-full justify-center">Go on with the exam</Button>
        </div>
      </div>
    </div>
  );
}
