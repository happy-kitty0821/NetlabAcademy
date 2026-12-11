"use client";

/**
 * The assignments list on a course page.
 *
 * Instructors (and admins) see every assignment, drafts included, with how
 * many students have turned it in, and can set new ones.  Students see the
 * published ones with where their own work stands.
 */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { CalendarClock, ChevronRight, ClipboardList, Plus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import type { Course } from "@/lib/courses-api";
import {
  assignmentHref, dueFor, dueRelative, formatDue, isClosed, listAssignments, submissionStateOf, type Assignment,
} from "@/lib/assignments-api";
import { errorText } from "@/lib/users-api";
import { AssignmentFormDialog } from "./AssignmentFormDialog";
import { StateChip } from "./StateChip";

export function AssignmentsSection({ course }: { course: Course }) {
  const router = useRouter();
  const [assignments, setAssignments] = useState<Assignment[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const manager = course.can_manage;
  const archived = course.status === "archived";

  const load = useCallback(async () => {
    setError(null);
    try {
      setAssignments(await listAssignments(course.id));
    } catch (err) {
      setError(errorText(err));
    }
  }, [course.id]);

  useEffect(() => { void load(); }, [load]);

  return (
    <section className="space-y-3 rounded-xl border border-line bg-panel p-4" aria-labelledby="assignments-title">
      <div className="flex items-center gap-2">
        <ClipboardList size={14} className="text-accent" aria-hidden="true" />
        <h2 id="assignments-title" className="flex-1 text-sm font-semibold text-fg">
          Assignments
          {assignments && assignments.length > 0 && (
            <span className="ml-1.5 font-normal text-fg-muted">{assignments.length}</span>
          )}
        </h2>
        {manager && !archived && (
          <Button size="sm" onClick={() => setCreating(true)}>
            <Plus size={13} aria-hidden="true" /> New assignment
          </Button>
        )}
      </div>

      {error ? (
        <p role="alert" className="py-6 text-center text-sm text-danger">
          {error} <button className="underline" onClick={() => void load()}>Retry</button>
        </p>
      ) : assignments === null ? (
        <div className="space-y-2" aria-busy="true">
          {[0, 1].map((i) => <div key={i} className="h-14 animate-pulse rounded-lg bg-overlay" />)}
        </div>
      ) : assignments.length === 0 ? (
        <div className="rounded-lg border border-dashed border-line px-4 py-8 text-center">
          <p className="text-sm font-medium text-fg">No assignments yet</p>
          <p className="mx-auto mt-1 max-w-sm text-xs text-fg-muted">
            {manager
              ? "Set a lab for your students: each one gets their own copy to work in, then turns it in for you to grade."
              : "Labs your instructor sets will appear here."}
          </p>
        </div>
      ) : (
        <ul className="divide-y divide-line">
          {assignments.map((a) => (
            <li key={a.id}>
              <Link href={assignmentHref(course.id, a.id)}
                className="group -mx-2 flex items-center gap-3 rounded-lg px-2 py-2.5 hover:bg-overlay">
                <span aria-hidden="true"
                  className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-accent-subtle text-accent">
                  <ClipboardList size={16} />
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-sm font-medium text-fg group-hover:text-accent">{a.title}</span>
                    {a.status === "draft" && (
                      <span className="shrink-0 rounded border border-warn/30 bg-warn/10 px-1.5 text-[10px] font-semibold uppercase tracking-wide text-warn">
                        Draft
                      </span>
                    )}
                  </div>
                  <div className="mt-0.5 flex items-center gap-1 text-[11px] text-fg-muted">
                    <CalendarClock size={11} aria-hidden="true" />
                    {dueFor(a) ? <span title={formatDue(dueFor(a))}>{isClosed(a) ? "Closed" : "Due"} {dueRelative(dueFor(a))}</span> : "No due date"}
                    <span aria-hidden="true">·</span>
                    {a.points} pts
                  </div>
                </div>
                {manager ? <Progress assignment={a} /> : <MyStatus assignment={a} />}
                <ChevronRight size={14} className="shrink-0 text-fg-subtle" aria-hidden="true" />
              </Link>
            </li>
          ))}
        </ul>
      )}

      {creating && (
        <AssignmentFormDialog courseId={course.id} onClose={() => setCreating(false)}
          onSaved={(a) => router.push(assignmentHref(course.id, a.id))} />
      )}
    </section>
  );
}

function Progress({ assignment }: { assignment: Assignment }) {
  const c = assignment.counts;
  if (!c || assignment.status === "draft") {
    return <span className="hidden text-[11px] text-fg-subtle sm:block">Not visible to students</span>;
  }
  const done = c.turned_in + c.returned;
  const pct = c.students ? Math.round((done / c.students) * 100) : 0;
  return (
    <div className="hidden w-36 shrink-0 sm:block" title={`${c.turned_in} to review · ${c.returned} returned · ${c.started} started`}>
      <div className="flex justify-between text-[11px] text-fg-muted">
        <span>{done}/{c.students} turned in</span>
        {c.turned_in > 0 && <span className="font-semibold text-ok">{c.turned_in} new</span>}
      </div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-overlay">
        <div className="h-full rounded-full bg-ok transition-[width]" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function MyStatus({ assignment }: { assignment: Assignment }) {
  const sub = assignment.my_submission;
  const state = submissionStateOf(assignment);
  return (
    <div className="flex shrink-0 items-center gap-2">
      {sub?.returned_at && sub.grade !== null && (
        <span className="text-xs font-semibold tabular-nums text-fg">{sub.grade}/{assignment.points}</span>
      )}
      <StateChip state={state} late={sub?.late} />
    </div>
  );
}
