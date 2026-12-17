"use client";

/**
 * A lab question's way into its lab, and, once the answers may be shown,
 * what the automatic checks found in it.
 */

import { CheckCircle2, Lightbulb, Network, Play, RotateCcw, XCircle } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { formatWhen } from "@/lib/assignments-api";
import type { LabCheckResult } from "@/lib/exams-api";

export function LabCard({ opened = false, savedAt, done = false, busy, disabled, onOpen, onStartOver }: {
  opened?: boolean;
  savedAt?: string | null;
  /** Its answer can't change any more: the lab can only be looked at. */
  done?: boolean;
  busy?: boolean;
  disabled?: boolean;
  /** Left out in a preview. */
  onOpen?: () => void;
  onStartOver?: () => void;
}) {
  return (
    <div className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-surface px-4 py-3.5">
      <span className="inline-flex size-10 shrink-0 items-center justify-center rounded-lg bg-accent-subtle text-accent">
        <Network size={19} aria-hidden="true" />
      </span>
      <div className="min-w-0 flex-1 basis-48">
        <p className="text-sm font-medium text-fg">
          {done ? (opened ? "The lab as it was handed in" : "The lab was never opened")
            : opened ? "Your lab is open" : "This question is a lab"}
        </p>
        <p className="text-xs text-fg-muted">
          {done ? (opened ? "You can run it again. Changes aren't kept." : "So there is nothing to check.")
            : opened ? (savedAt ? `Last saved ${formatWhen(savedAt)}. You can go back to it.` : "Nothing saved yet.")
            : "It opens in the workspace. Your work is saved as you go, and the clock keeps running."}
        </p>
      </div>
      {(!done || opened) && (
        <div className="flex flex-wrap gap-2">
          {onStartOver && opened && !done && (
            <Button type="button" size="sm" variant="ghost" data-ripple disabled={busy || disabled} onClick={onStartOver}>
              <RotateCcw size={13} aria-hidden="true" /> Start over
            </Button>
          )}
          <Button type="button" size="sm" variant={done ? "secondary" : undefined} data-ripple loading={busy}
            disabled={disabled || !onOpen} onClick={onOpen}>
            <Play size={13} aria-hidden="true" /> {done ? "Look at the lab" : opened ? "Continue in the lab" : "Open the lab"}
          </Button>
        </div>
      )}
    </div>
  );
}

/** The checks with the same group together, the ones without a group first. */
function inGroups(checks: LabCheckResult[]): [string, LabCheckResult[]][] {
  const groups = new Map<string, LabCheckResult[]>([["", []]]);
  for (const c of checks) groups.set(c.group ?? "", [...(groups.get(c.group ?? "") ?? []), c]);
  return [...groups].filter(([, items]) => items.length);
}

export function LabChecks({ checks, error }: { checks: LabCheckResult[]; error?: string }) {
  if (!checks.length) return null;
  const earned = checks.reduce((s, c) => s + c.earned, 0);
  const total = checks.reduce((s, c) => s + c.points, 0);
  return (
    <section aria-label="Automatic checks" className="overflow-hidden rounded-lg border border-line">
      <div className="flex items-center gap-2 border-b border-line bg-overlay px-3 py-2 text-xs">
        <span className="flex-1 font-semibold text-fg">Automatic checks</span>
        <span className={"tabular-nums " + (earned === total ? "text-ok" : "text-fg-muted")}>{earned}/{total}</span>
      </div>
      {error && <p className="border-b border-line px-3 py-2 text-xs text-danger">The lab couldn&apos;t be started: {error}</p>}
      {inGroups(checks).map(([group, items]) => (
        <div key={group} className="border-b border-line last:border-b-0">
          {group && (
            <p className="flex items-center gap-2 bg-overlay px-3 py-1.5 text-xs">
              <span className="font-semibold text-fg">{group}</span>
              {items.some((c) => c.group_all) && (
                <span className="rounded bg-warn/10 px-1.5 py-0.5 text-[10px] font-semibold text-warn">All or nothing</span>
              )}
            </p>
          )}
          <ul className="divide-y divide-line">
            {items.map((c) => (
              <li key={c.id} className="flex items-start gap-2 px-3 py-2">
                {c.passed ? <CheckCircle2 size={15} className="mt-0.5 shrink-0 text-ok" aria-label="Passed" />
                  : <XCircle size={15} className="mt-0.5 shrink-0 text-danger" aria-label="Failed" />}
                <div className="min-w-0 flex-1">
                  <p className="break-words text-sm text-fg">{c.label}</p>
                  <p className="break-words text-[11px] text-fg-muted">
                    {c.detail}{c.group_failed && " Another check of the group failed, so it earns nothing."}
                  </p>
                  {!c.passed && c.hint && (
                    <p className="mt-1 flex items-start gap-1 text-[11px] text-fg">
                      <Lightbulb size={12} className="mt-px shrink-0 text-warn" aria-label="Hint" /> {c.hint}
                    </p>
                  )}
                </div>
                <span className="shrink-0 text-xs tabular-nums text-fg-muted">{c.earned}/{c.points}</span>
              </li>
            ))}
          </ul>
        </div>
      ))}
    </section>
  );
}
