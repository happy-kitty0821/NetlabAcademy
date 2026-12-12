"use client";

/**
 * The course page's summary: a few numbers under the header and an "Up next"
 * list of the nearest deadlines.
 *
 * Teachers see the class (students, assignments, work to grade, exams);
 * students see their own work (to do, missing, open exams, next due).  Both
 * read the course's assignments and exams once, here, beside the sections
 * that list them.
 */

import { useEffect, useState } from "react";
import Link from "next/link";
import {
  AlertTriangle, CalendarClock, CheckCircle2, ClipboardList, FileQuestion, Inbox, ListTodo, Users,
  type LucideIcon,
} from "lucide-react";
import {
  assignmentHref, dueFor, dueRelative, formatDue, listAssignments, submissionStateOf, type Assignment,
} from "@/lib/assignments-api";
import { examHref, listExams, type Exam } from "@/lib/exams-api";
import type { Course } from "@/lib/courses-api";

export interface CourseWork {
  assignments: Assignment[];
  exams: Exam[];
}

/** The course's assignments and exams; null while loading or if they couldn't be read. */
export function useCourseWork(courseId: string): CourseWork | null {
  const [work, setWork] = useState<CourseWork | null>(null);
  useEffect(() => {
    let live = true;
    Promise.all([listAssignments(courseId), listExams(courseId)])
      .then(([assignments, exams]) => { if (live) setWork({ assignments, exams }); })
      .catch(() => { /* the sections below show their own errors */ });
    return () => { live = false; };
  }, [courseId]);
  return work;
}

const DONE = new Set(["submitted", "returned"]);

// ── Numbers ──────────────────────────────────────────────────────────────────

type Tone = "accent" | "ok" | "warn" | "danger" | "muted";

const TONE: Record<Tone, string> = {
  accent: "bg-accent-subtle text-accent",
  ok: "bg-ok/10 text-ok",
  warn: "bg-warn/10 text-warn",
  danger: "bg-danger/10 text-danger",
  muted: "bg-overlay text-fg-muted",
};

function Stat({ icon: Icon, label, value, sub, tone = "accent", href }: {
  icon: LucideIcon; label: string; value: React.ReactNode; sub?: React.ReactNode; tone?: Tone; href?: string;
}) {
  const body = (
    <>
      <span className={"hidden size-9 shrink-0 items-center justify-center rounded-lg sm:flex " + TONE[tone]} aria-hidden="true">
        <Icon size={16} />
      </span>
      <span className="min-w-0">
        <span className="block truncate text-[11px] font-medium uppercase tracking-wide text-fg-subtle">{label}</span>
        <span className="block truncate text-lg font-semibold leading-tight tabular-nums text-fg">{value}</span>
        {sub && <span className="block truncate text-[11px] text-fg-muted">{sub}</span>}
      </span>
    </>
  );
  const cls = "flex min-w-0 items-center gap-3 bg-panel px-4 py-3";
  return href ? (
    <Link href={href} data-ripple className={cls + " transition-colors hover:bg-overlay/60"}>{body}</Link>
  ) : (
    <div className={cls}>{body}</div>
  );
}

/** Four numbers under the course header. */
export function CourseStats({ course, work, onStudents }: {
  course: Course; work: CourseWork | null; onStudents?: () => void;
}) {
  const loading = work === null;
  const dash = <span className="text-fg-subtle">—</span>;
  // A 1px gap over the line colour draws the dividers between the tiles.
  const grid = "grid grid-cols-2 gap-px border-t border-line bg-line lg:grid-cols-4";

  if (course.can_manage) {
    const assignments = work?.assignments ?? [];
    const published = assignments.filter((a) => a.status === "published");
    const drafts = assignments.length - published.length;
    const toGrade = published.reduce((n, a) => n + (a.counts?.turned_in ?? 0), 0);
    const exams = work?.exams ?? [];
    const liveExams = exams.filter((e) => e.status === "published").length;
    return (
      <div className={grid}>
        <button type="button" onClick={onStudents} data-ripple
          className="flex min-w-0 items-center gap-3 bg-panel px-4 py-3 text-left transition-colors hover:bg-overlay/60">
          <span className={"hidden size-9 shrink-0 items-center justify-center rounded-lg sm:flex " + TONE.accent} aria-hidden="true">
            <Users size={16} />
          </span>
          <span className="min-w-0">
            <span className="block truncate text-[11px] font-medium uppercase tracking-wide text-fg-subtle">Students</span>
            <span className="block text-lg font-semibold leading-tight tabular-nums text-fg">{course.student_count}</span>
            <span className="block truncate text-[11px] text-fg-muted">See the class list</span>
          </span>
        </button>
        <Stat icon={ClipboardList} label="Assignments" value={loading ? dash : published.length}
          sub={loading ? undefined : drafts ? `${drafts} draft${drafts === 1 ? "" : "s"}` : "All published"} />
        <Stat icon={Inbox} label="To grade" value={loading ? dash : toGrade} tone={toGrade ? "warn" : "ok"}
          sub={loading ? undefined : toGrade ? "Waiting for you" : "All caught up"}
          href={`/courses/${course.id}/gradebook`} />
        <Stat icon={FileQuestion} label="Exams" value={loading ? dash : liveExams}
          sub={loading ? undefined : exams.length === 0 ? "None yet"
            : exams.length - liveExams ? `${exams.length - liveExams} draft` : "All published"} />
      </div>
    );
  }

  const now = Date.now();
  const mine = (work?.assignments ?? []).map((a) => ({ a, state: submissionStateOf(a, now) }));
  const todo = mine.filter(({ state }) => !DONE.has(state) && state !== "missing").length;
  const missing = mine.filter(({ state }) => state === "missing").length;
  const done = mine.filter(({ state }) => DONE.has(state)).length;
  const openExams = (work?.exams ?? []).filter((e) => e.mine?.state === "open").length;
  return (
    <div className={grid}>
      <Stat icon={ListTodo} label="To do" value={loading ? dash : todo}
        sub={loading ? undefined : todo ? "Still to finish" : "Nothing waiting"} />
      <Stat icon={AlertTriangle} label="Missing" value={loading ? dash : missing} tone={missing ? "danger" : "muted"}
        sub={loading ? undefined : missing ? "Past the due date" : "None"} />
      <Stat icon={CheckCircle2} label="Turned in" value={loading ? dash : done} tone="ok"
        sub={loading ? undefined : `of ${mine.length} assignment${mine.length === 1 ? "" : "s"}`} />
      <Stat icon={FileQuestion} label="Open exams" value={loading ? dash : openExams}
        sub={loading ? undefined : openExams ? "You can take now" : "None open"} />
    </div>
  );
}

// ── Up next ──────────────────────────────────────────────────────────────────

interface Deadline {
  key: string;
  kind: "assignment" | "exam";
  title: string;
  at: string;
  href: string;
  note?: string;
}

function deadlines(course: Course, work: CourseWork, now: number): Deadline[] {
  const items: Deadline[] = [];
  for (const a of work.assignments) {
    if (a.status !== "published") continue;
    const due = course.can_manage ? a.due_at : dueFor(a);
    if (!due || new Date(due).getTime() < now) continue;
    if (!course.can_manage && DONE.has(submissionStateOf(a, now))) continue;
    const waiting = a.counts ? a.counts.students - a.counts.turned_in - a.counts.returned : 0;
    items.push({
      key: `a-${a.id}`, kind: "assignment", title: a.title, at: due, href: assignmentHref(course.id, a.id),
      note: course.can_manage && a.counts ? `${waiting} still to turn in` : undefined,
    });
  }
  for (const e of work.exams) {
    const closes = e.mine?.closes_at ?? e.closes_at;
    if (e.status !== "published" || !closes || new Date(closes).getTime() < now) continue;
    if (e.mine && !e.mine.can_start && !e.mine.open_attempt_id) continue;
    items.push({ key: `e-${e.id}`, kind: "exam", title: e.title, at: closes, href: examHref(course.id, e.id), note: "Exam closes" });
  }
  return items.sort((x, y) => new Date(x.at).getTime() - new Date(y.at).getTime());
}

/** The nearest deadlines: assignments due and exams closing. */
export function UpNext({ course, work }: { course: Course; work: CourseWork | null }) {
  const items = work ? deadlines(course, work, Date.now()) : null;
  return (
    <section className="rounded-xl border border-line bg-panel p-4" aria-labelledby="up-next-title">
      <div className="flex items-center gap-2">
        <CalendarClock size={14} className="text-accent" aria-hidden="true" />
        <h2 id="up-next-title" className="flex-1 text-sm font-semibold text-fg">Up next</h2>
        {items && items.length > 0 && <span className="text-[11px] tabular-nums text-fg-muted">{items.length}</span>}
      </div>
      {items === null ? (
        <div className="mt-3 space-y-2" aria-busy="true">
          {[0, 1].map((i) => <div key={i} className="h-10 animate-pulse rounded-md bg-overlay" />)}
        </div>
      ) : items.length === 0 ? (
        <p className="mt-3 rounded-md bg-overlay px-3 py-2.5 text-xs text-fg-muted">
          {course.can_manage ? "No upcoming due dates. Set one on an assignment to see it here." : "Nothing due soon. You're up to date."}
        </p>
      ) : (
        <ol className="mt-2 space-y-0.5">
          {items.slice(0, 4).map((d) => {
            const Icon = d.kind === "exam" ? FileQuestion : ClipboardList;
            const soon = new Date(d.at).getTime() - Date.now() < 2 * 86_400_000;
            return (
              <li key={d.key}>
                <Link href={d.href} data-ripple title={formatDue(d.at)}
                  className="-mx-2 flex items-center gap-2.5 rounded-lg px-2 py-2 transition-colors hover:bg-overlay">
                  <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-accent-subtle text-accent" aria-hidden="true">
                    <Icon size={13} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-xs font-medium text-fg">{d.title}</span>
                    {d.note && <span className="block truncate text-[11px] text-fg-muted">{d.note}</span>}
                  </span>
                  <span className={"shrink-0 rounded-full px-2 py-0.5 text-[11px] font-medium " +
                    (soon ? "bg-warn/10 text-warn" : "bg-overlay text-fg-muted")}>
                    {dueRelative(d.at)}
                  </span>
                </Link>
              </li>
            );
          })}
        </ol>
      )}
    </section>
  );
}
