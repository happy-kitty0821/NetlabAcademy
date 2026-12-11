"use client";

/**
 * AssignmentPanel — the assignment a lab is a student's work for, beside
 * the canvas, so the student can read the task while building it: the
 * instructions, when it's due (and whether it still takes work), turn-ins
 * left, and the automatic checks, with "Check my work" when the instructor
 * allows it.  The course's instructor opening a student's lab sees the
 * instructions too.
 */

import { useCallback, useEffect, useState } from "react";
import { CalendarClock, ExternalLink, Gauge, RefreshCw, Trophy } from "lucide-react";
import { Markdown } from "@/components/ui/Markdown";
import { CheckResults } from "@/components/courses/assignments/Checks";
import { StateChip } from "@/components/courses/assignments/StateChip";
import {
  assignmentHref, checkMyWork, dueFor, dueRelative, formatDue, getAssignment, isClosed,
  resubmitLabel, submissionStateOf, type Assignment,
} from "@/lib/assignments-api";
import { errorText } from "@/lib/users-api";

export function AssignmentPanel({ assignmentId, labId, isOwner, dirty, refreshKey }: {
  assignmentId: string;
  /** The lab open in the workspace: checks only run when it is the student's own work. */
  labId: string;
  isOwner: boolean;
  /** Unsaved changes: the checks run on the saved lab. */
  dirty: boolean;
  /** Changes when the work is turned in, so the panel reloads. */
  refreshKey: string;
}) {
  const [assignment, setAssignment] = useState<Assignment | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [checkError, setCheckError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setAssignment(await getAssignment(assignmentId));
    } catch (err) {
      setError(errorText(err));
    }
  }, [assignmentId]);

  useEffect(() => { void load(); }, [load, refreshKey]);

  if (error) {
    return (
      <p role="alert" className="px-4 py-6 text-center text-xs text-danger">
        {error} <button className="underline" onClick={() => void load()}>Retry</button>
      </p>
    );
  }
  if (!assignment) {
    return (
      <div className="space-y-2 p-4" aria-busy="true">
        <div className="h-4 w-2/3 animate-pulse rounded bg-overlay" />
        <div className="h-24 animate-pulse rounded bg-overlay" />
      </div>
    );
  }

  const sub = assignment.my_submission;
  const mine = Boolean(isOwner && sub?.lab_id === labId);
  const due = dueFor(assignment);
  const overdue = Boolean(due && new Date(due).getTime() < Date.now());
  const closed = isClosed(assignment);
  const left = mine ? sub?.turn_ins_left ?? null : null;
  const total = assignment.checks.reduce((n, c) => n + c.points, 0);
  const canCheck = mine && assignment.checks.length > 0 && assignment.checks_visible;

  async function check() {
    setChecking(true);
    setCheckError(null);
    try {
      const updated = await checkMyWork(assignment!.id);
      setAssignment((a) => (a ? { ...a, my_submission: updated } : a));
    } catch (err) {
      setCheckError(errorText(err));
    } finally {
      setChecking(false);
    }
  }

  return (
    <div className="flex flex-col">
      <div className="border-b border-line px-4 py-3">
        <div className="flex items-start gap-2">
          <div className="min-w-0 flex-1">
            <p className="truncate text-[11px] font-medium text-fg-muted">{assignment.course_name}</p>
            <h2 className="text-sm font-semibold leading-snug">{assignment.title}</h2>
          </div>
          <a href={assignmentHref(assignment.course_id, assignment.id)} target="_blank" rel="noreferrer" data-ripple
            className="shrink-0 rounded p-1 text-fg-subtle hover:bg-surface hover:text-accent"
            title="Open the assignment page in a new tab" aria-label="Open the assignment page in a new tab">
            <ExternalLink size={13} aria-hidden="true" />
          </a>
        </div>
        {mine && <div className="mt-2"><StateChip state={submissionStateOf(assignment)} late={sub?.late} /></div>}
        <dl className="mt-3 space-y-1.5 text-xs">
          <div className="flex items-start gap-2">
            <CalendarClock size={13} className="mt-px shrink-0 text-fg-subtle" aria-hidden="true" />
            <dt className="sr-only">Due</dt>
            <dd className={overdue ? "text-danger" : "text-fg"}>
              {due ? <>{formatDue(due)} <span className="text-fg-muted">· {closed ? `closed ${dueRelative(due)}` : dueRelative(due)}</span></>
                : "No due date"}
              {due && !closed && (
                <span className="block text-[11px] text-fg-muted">
                  {assignment.accept_late ? "Late work is accepted, marked late." : "It closes then: no late work."}
                </span>
              )}
            </dd>
          </div>
          <div className="flex items-start gap-2">
            <Trophy size={13} className="mt-px shrink-0 text-fg-subtle" aria-hidden="true" />
            <dt className="sr-only">Points and resubmissions</dt>
            <dd className="text-fg">
              {assignment.points} points
              <span className="block text-[11px] text-fg-muted">
                {left !== null && (sub?.turn_ins ?? 0) > 0
                  ? left === 0 ? "No turn-ins left" : `${left} turn-in${left === 1 ? "" : "s"} left`
                  : resubmitLabel(assignment.max_resubmits)}
              </span>
            </dd>
          </div>
        </dl>
      </div>

      <section className="border-b border-overlay px-4 py-3" aria-labelledby="ap-instructions">
        <h3 id="ap-instructions" className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">Instructions</h3>
        {assignment.instructions.trim()
          ? <Markdown className="text-[13px]">{assignment.instructions}</Markdown>
          : <p className="text-xs text-fg-muted">No written instructions.</p>}
      </section>

      {assignment.checks.length > 0 && (
        <section className="space-y-2 px-4 py-3" aria-labelledby="ap-checks">
          <div className="flex items-center gap-2">
            <h3 id="ap-checks" className="flex-1 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
              Automatic checks · {total} pts
            </h3>
            {canCheck && (
              <button type="button" onClick={() => void check()} disabled={checking || dirty} data-ripple
                title={dirty ? "Save your lab first: the checks run on the saved lab" : "Run the checks on your saved lab"}
                className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-fg hover:bg-surface disabled:cursor-not-allowed disabled:opacity-50">
                <RefreshCw size={11} className={checking ? "animate-spin" : ""} aria-hidden="true" />
                {checking ? "Checking…" : "Check my work"}
              </button>
            )}
          </div>
          {canCheck && dirty && (
            <p className="text-[11px] text-warn">Save your lab first: the checks run on the saved lab.</p>
          )}
          {mine && sub?.checked_at ? (
            <CheckResults assignment={assignment} submission={sub} />
          ) : (assignment.checks_visible || !mine) ? (
            <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line text-xs">
              {assignment.checks.map((c) => (
                <li key={c.id} className="flex items-center gap-2 px-2.5 py-1.5">
                  <Gauge size={11} className="shrink-0 text-fg-subtle" aria-hidden="true" />
                  <span className="flex-1">{c.label}</span>
                  <span className="tabular-nums text-fg-muted">{c.points}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-xs text-fg-muted">They run when you turn it in. You see the results once it&apos;s returned.</p>
          )}
          {canCheck && (
            <p className="text-[11px] leading-relaxed text-fg-muted">
              Run <code className="rounded border border-line bg-overlay px-1 font-mono">write memory</code> on routers and
              switches before saving, so the checks see their configuration.
            </p>
          )}
          {checkError && <p role="alert" className="text-xs text-danger">{checkError}</p>}
        </section>
      )}
    </div>
  );
}
