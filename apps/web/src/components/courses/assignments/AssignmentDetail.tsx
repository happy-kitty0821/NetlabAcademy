"use client";

/**
 * /courses/<course>/assignments/<assignment>
 *
 * Students: the instructions (Markdown) and their own work — start (get a
 * copy of the starting lab), open it in the workspace, turn it in,
 * unsubmit, and see the grade and feedback once it's returned.
 *
 * Instructors and admins: edit / publish / delete the assignment, how the
 * class is getting on, and every student's work, with a grading dialog to
 * grade it and hand it back (and go on to the next one to grade).  Missing
 * work can be graded too, one by one or all at once with a 0.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  CalendarClock, CheckCircle2, ChevronRight, ClipboardList, CopyPlus, ExternalLink, FileText,
  FlaskConical, Gauge, Inbox, MessageSquareText, Pencil, Play, RefreshCw, RotateCcw, Search, Send, SkipForward,
  Trash2, Trophy, Undo2, UserRound, Users,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { Markdown, MarkdownField } from "@/components/ui/Markdown";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import {
  assignmentHref, checkMyWork, deleteAssignment, dueFor, dueRelative, formatDue, formatWhen, getAssignment,
  gradeMissing, isClosed, listSubmissions, rerunChecks, resetMyLab, resetStudentLab, resubmitLabel, returnSubmission,
  startAssignment,
  submissionStateOf, submitAssignment, turnInBlock, unsubmitAssignment, updateAssignment, workspaceHref,
  type Assignment, type Submission, type SubmissionState,
} from "@/lib/assignments-api";
import { getCourse, type Course } from "@/lib/courses-api";
import { errorText, fieldErrors } from "@/lib/users-api";
import { AssignmentFormDialog } from "./AssignmentFormDialog";
import { DuplicateDialog, ExtensionDialog } from "./AssignmentTools";
import { CheckResults, ChecksEditor } from "./Checks";
import { StateChip } from "./StateChip";

type Notice = { kind: "ok" | "error"; text: string } | null;

const CARD = "rounded-xl border border-line bg-panel";

function initials(name: string): string {
  const parts = name.replace(/@.*/, "").split(/[\s._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "?") + (parts[1]?.[0] ?? "")).toUpperCase();
}

function Avatar({ name, size = "md" }: { name: string; size?: "md" | "lg" }) {
  return (
    <span aria-hidden="true"
      className={"inline-flex shrink-0 items-center justify-center rounded-full bg-accent-subtle font-semibold text-accent " +
        (size === "lg" ? "h-10 w-10 text-sm" : "h-8 w-8 text-[11px]")}>
      {initials(name)}
    </span>
  );
}

function percentOf(value: number | null, total: number): number | null {
  return value === null || !total ? null : Math.round((value / total) * 100);
}

/** The colour of a score: green from 80 %, amber from 50 %, red below. */
function scoreTone(pct: number | null): string {
  if (pct === null) return "text-fg-subtle";
  return pct >= 80 ? "text-ok" : pct >= 50 ? "text-warn" : "text-danger";
}

function scoreBar(pct: number | null): string {
  if (pct === null) return "bg-line";
  return pct >= 80 ? "bg-ok" : pct >= 50 ? "bg-warn" : "bg-danger";
}

function SectionTitle({ icon: Icon, children, aside, id }: {
  icon: React.ElementType; children: React.ReactNode; aside?: React.ReactNode; id?: string;
}) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      <h2 id={id} className="flex flex-1 items-center gap-2 text-sm font-semibold text-fg">
        <span className="inline-flex h-6 w-6 items-center justify-center rounded-md bg-accent-subtle text-accent">
          <Icon size={13} aria-hidden="true" />
        </span>
        {children}
      </h2>
      {aside}
    </div>
  );
}

export function AssignmentDetail() {
  const { courseId, assignmentId } = useParams<{ courseId: string; assignmentId: string }>();
  const router = useRouter();
  const confirm = useConfirm();
  const [assignment, setAssignment] = useState<Assignment | null>(null);
  const [course, setCourse] = useState<Course | null>(null);
  const [missing, setMissing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [editing, setEditing] = useState(false);
  const [copying, setCopying] = useState(false);
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      const [a, c] = await Promise.all([getAssignment(assignmentId), getCourse(courseId)]);
      setAssignment(a);
      setCourse(c);
    } catch (err) {
      if ((err as { error?: { code?: string } })?.error?.code === "not_found") setMissing(true);
      else setLoadError(errorText(err));
    }
  }, [assignmentId, courseId]);

  useEffect(() => { void load(); }, [load]);

  if (missing) {
    return (
      <div className="mx-auto flex max-w-md flex-col items-center gap-3 py-16 text-center">
        <span className="inline-flex h-11 w-11 items-center justify-center rounded-full bg-overlay text-fg-subtle">
          <ClipboardList size={20} aria-hidden="true" />
        </span>
        <p className="text-sm font-medium text-fg">Assignment not found</p>
        <p className="text-xs text-fg-muted">It may have been deleted, or it isn&apos;t published yet.</p>
        <Button as="a" size="sm" variant="secondary" href={`/courses/${courseId}`} data-ripple>Back to the course</Button>
      </div>
    );
  }
  if (loadError) {
    return (
      <div role="alert" className="mx-auto max-w-md py-16 text-center text-sm text-danger">
        {loadError} <button className="underline" onClick={() => void load()}>Retry</button>
      </div>
    );
  }
  if (!assignment || !course) {
    return (
      <div className="mx-auto max-w-[100rem] space-y-4" aria-busy="true">
        <div className="h-4 w-48 animate-pulse rounded bg-overlay" />
        <div className="h-52 animate-pulse rounded-xl bg-overlay" />
        <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_19rem] 2xl:grid-cols-[minmax(0,1fr)_21rem]">
          <div className="h-72 animate-pulse rounded-xl bg-overlay" />
          <div className="h-56 animate-pulse rounded-xl bg-overlay" />
        </div>
      </div>
    );
  }

  const manager = course.can_manage;
  const draft = assignment.status === "draft";
  // A student's own due date: an extension's, if they have one.
  const due = dueFor(assignment);
  const extended = Boolean(!manager && assignment.my_due_at && assignment.my_due_at !== assignment.due_at);
  const overdue = Boolean(due && new Date(due).getTime() < Date.now());
  const checkPoints = assignment.checks.reduce((sum, c) => sum + c.points, 0);

  async function publish() {
    if (!assignment) return;
    const ok = await confirm({
      title: `Publish ${assignment.title}?`,
      message: "Every student in the course will see it and can start working on their own copy.",
      confirmLabel: "Publish",
      tone: "accent",
      from: { label: "Draft", icon: Pencil },
      to: { label: course?.code || "Students", icon: Send },
      details: [{ label: "Students", value: course?.student_count ?? 0 },
                { label: "Due", value: formatDue(assignment.due_at) }],
      log: `%ASSIGN-5-PUBLISH: ${assignment.title} pushed to ${course?.student_count ?? 0} student(s)`,
    });
    if (!ok) return;
    setBusy(true);
    try {
      setAssignment(await updateAssignment(assignment.id, { status: "published" }));
      setNotice({ kind: "ok", text: "Published. Students can see it now." });
    } catch (err) {
      setNotice({ kind: "error", text: errorText(err) });
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!assignment) return;
    const started = assignment.counts?.started ?? 0;
    const ok = await confirm({
      title: `Delete ${assignment.title}?`,
      message: "The assignment and its grades and feedback are deleted for good. Students keep their own labs.",
      confirmLabel: "Delete assignment",
      tone: "danger",
      from: { label: assignment.title, icon: ClipboardList },
      to: { label: "Deleted", icon: Trash2 },
      details: [{ label: "Students who started", value: started }],
      log: `%ASSIGN-3-DELETE: ${assignment.title} and ${started} submission(s) will be removed`,
    });
    if (!ok) return;
    setBusy(true);
    try {
      await deleteAssignment(assignment.id);
      router.push(`/courses/${courseId}`);
    } catch (err) {
      setNotice({ kind: "error", text: errorText(err) });
      setBusy(false);
    }
  }

  const refresh = () => void getAssignment(assignment.id).then(setAssignment);

  return (
    <div className="mx-auto max-w-[100rem] space-y-4">
      <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1 text-xs text-fg-muted">
        <Link href="/courses" className="hover:text-fg">Courses</Link>
        <ChevronRight size={12} className="shrink-0 text-fg-subtle" aria-hidden="true" />
        <Link href={`/courses/${courseId}`} className="truncate hover:text-fg">{course.name}</Link>
        <ChevronRight size={12} className="shrink-0 text-fg-subtle" aria-hidden="true" />
        <span className="truncate text-fg">{assignment.title}</span>
      </nav>

      <header className={CARD + " overflow-hidden"}>
        <div className={"h-1 " + (draft ? "bg-warn" : "bg-accent")} aria-hidden="true" />
        <div className="flex flex-col gap-4 p-5 sm:flex-row sm:items-start">
          <span className="hidden h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-accent-subtle text-accent sm:inline-flex">
            <ClipboardList size={22} aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold uppercase tracking-wide">
              {course.code && <span className="font-mono text-accent">{course.code}</span>}
              <span className="text-fg-muted">Lab assignment</span>
              {draft ? (
                <span className="rounded-full border border-warn/30 bg-warn/10 px-2 py-0.5 normal-case tracking-normal text-warn">
                  Draft · students can&apos;t see it
                </span>
              ) : manager && (
                <span className="rounded-full border border-ok/30 bg-ok/10 px-2 py-0.5 normal-case tracking-normal text-ok">
                  Published{assignment.published_at ? ` ${formatWhen(assignment.published_at)}` : ""}
                </span>
              )}
            </div>
            <h1 className="text-xl font-semibold leading-tight text-fg sm:text-2xl">{assignment.title}</h1>
          </div>
          {manager && (
            <div className="flex flex-wrap gap-2 sm:justify-end">
              {draft && course.status === "active" && (
                <Button size="sm" disabled={busy} onClick={() => void publish()} data-ripple>
                  <Send size={13} aria-hidden="true" /> Publish
                </Button>
              )}
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => setEditing(true)} data-ripple>
                <Pencil size={13} aria-hidden="true" /> Edit
              </Button>
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => setCopying(true)} data-ripple>
                <CopyPlus size={13} aria-hidden="true" /> Duplicate
              </Button>
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => void remove()} data-ripple
                className="text-danger hover:bg-danger/10 hover:text-danger" aria-label="Delete assignment">
                <Trash2 size={13} aria-hidden="true" /> <span className="sm:sr-only">Delete</span>
              </Button>
            </div>
          )}
        </div>

        <dl className="grid grid-cols-2 border-t border-line lg:grid-cols-4">
          <Fact icon={CalendarClock} label={extended ? "Your due date" : "Due"} tone={overdue ? "text-danger" : undefined}
            value={due ? formatDue(due) : "No due date"}
            sub={due ? (
              <>
                <span className={overdue ? "text-danger" : ""}>
                  {overdue && !assignment.accept_late ? "Closed " : ""}{dueRelative(due)}
                </span>
                {assignment.accept_late ? " · late work accepted" : !overdue && " · then it closes"}
                {extended && (
                  <span className="ml-1.5 rounded border border-warn/30 bg-warn/10 px-1 font-medium text-warn"
                    title={`Everyone else: ${formatDue(assignment.due_at)}`}>Extended</span>
                )}
              </>
            ) : "Turn in any time"} />
          <Fact icon={Trophy} label="Points" value={`${assignment.points}`} sub={resubmitLabel(assignment.max_resubmits)} />
          <Fact icon={FlaskConical} label="Starting lab"
            value={assignment.starter_device_count ? (assignment.starter_lab?.name ?? "A lab") : "Empty canvas"}
            sub={assignment.starter_device_count ? `${assignment.starter_device_count} devices` : "Build from scratch"} />
          <Fact icon={Gauge} label="Automatic checks"
            value={assignment.checks.length ? `${assignment.checks.length} check${assignment.checks.length === 1 ? "" : "s"}` : "None"}
            sub={assignment.checks.length
              ? `${checkPoints} pts${!manager && assignment.checks_visible ? " · you can run them" : ""}`
              : "Graded by hand"} />
        </dl>
      </header>

      {notice && (
        <div role={notice.kind === "error" ? "alert" : "status"}
          className={"flex items-center gap-2 rounded-lg border px-3 py-2 text-sm " +
            (notice.kind === "error" ? "border-danger/40 bg-danger/5 text-danger" : "border-ok/40 bg-ok/5 text-ok")}>
          {notice.kind === "ok" && <CheckCircle2 size={14} aria-hidden="true" />}
          <span className="flex-1">{notice.text}</span>
          <button type="button" onClick={() => setNotice(null)} className="text-xs underline opacity-80 hover:opacity-100">
            Dismiss
          </button>
        </div>
      )}

      <div className="grid items-start gap-4 lg:grid-cols-[minmax(0,1fr)_19rem] 2xl:grid-cols-[minmax(0,1fr)_21rem]">
        <div className="min-w-0 space-y-4">
          <section className={CARD + " p-5"} aria-labelledby="instructions-title">
            <SectionTitle icon={FileText} id="instructions-title">Instructions</SectionTitle>
            {assignment.instructions.trim() ? (
              <Markdown className="mt-3 max-w-4xl">{assignment.instructions}</Markdown>
            ) : (
              <div className="mt-3 rounded-lg border border-dashed border-line px-4 py-6 text-center text-xs text-fg-muted">
                No written instructions.
                {manager && (
                  <> <button type="button" onClick={() => setEditing(true)} className="font-medium text-accent hover:underline">
                    Add some
                  </button> — Markdown works: headings, lists, tables and configuration blocks.</>
                )}
              </div>
            )}
          </section>

          {manager && <ChecksEditor assignment={assignment} onSaved={setAssignment} />}

          {!manager && assignment.my_submission?.returned_at && assignment.my_submission.feedback.trim() && (
            <section className={CARD + " p-5"} aria-labelledby="feedback-title">
              <SectionTitle icon={MessageSquareText} id="feedback-title"
                aside={<span className="text-[11px] text-fg-muted">{formatWhen(assignment.my_submission.returned_at)}</span>}>
                Feedback from your instructor
              </SectionTitle>
              <div className="mt-3 rounded-lg border-l-[3px] border-accent bg-overlay/60 px-4 py-3">
                <Markdown>{assignment.my_submission.feedback}</Markdown>
              </div>
            </section>
          )}

          {!manager && assignment.checks.length > 0 && assignment.my_submission?.lab_id && (
            <MyChecks assignment={assignment} submission={assignment.my_submission} archived={course.status === "archived"}
              onChange={(sub) => setAssignment((a) => (a ? { ...a, my_submission: sub } : a))} />
          )}
        </div>

        <aside className="order-first space-y-4 lg:sticky lg:top-4 lg:order-none">
          {manager ? (
            <ClassProgress assignment={assignment} />
          ) : (
            <MyWork assignment={assignment} archived={course.status === "archived"}
              onChange={(sub) => setAssignment((a) => (a ? { ...a, my_submission: sub } : a))} />
          )}
        </aside>
      </div>

      {manager && <Submissions assignment={assignment} onChanged={refresh} />}

      {copying && (
        <DuplicateDialog assignment={assignment} onClose={() => setCopying(false)}
          onCopied={(copy) => { setCopying(false); router.push(assignmentHref(copy.course_id, copy.id)); }} />
      )}

      {editing && (
        <AssignmentFormDialog courseId={courseId} assignment={assignment} onClose={() => setEditing(false)}
          onSaved={(a) => { setAssignment(a); setEditing(false); setNotice({ kind: "ok", text: "Assignment updated." }); }} />
      )}
    </div>
  );
}

function Fact({ icon: Icon, label, value, sub, tone }: {
  icon: React.ElementType; label: string; value: string; sub?: React.ReactNode; tone?: string;
}) {
  return (
    <div className="flex min-w-0 gap-3 border-line px-5 py-3.5 [&:nth-child(2n)]:border-l lg:[&:not(:first-child)]:border-l [&:nth-child(n+3)]:border-t lg:[&:nth-child(n+3)]:border-t-0">
      <Icon size={15} className="mt-0.5 shrink-0 text-fg-subtle" aria-hidden="true" />
      <div className="min-w-0">
        <dt className="text-[11px] font-medium text-fg-muted">{label}</dt>
        <dd className={"truncate text-sm font-semibold " + (tone ?? "text-fg")} title={value}>{value}</dd>
        {sub && <dd className="text-[11px] leading-snug text-fg-muted">{sub}</dd>}
      </div>
    </div>
  );
}

// ── Instructor: how the class is getting on ─────────────────────────────────

function ClassProgress({ assignment }: { assignment: Assignment }) {
  const c = assignment.counts;
  if (!c) return null;
  const working = Math.max(0, c.started - c.turned_in - c.returned);
  const notStarted = Math.max(0, c.students - c.started);
  const parts = [
    { label: "To grade", value: c.turned_in, bar: "bg-ok", dot: "bg-ok" },
    { label: "Returned", value: c.returned, bar: "bg-accent", dot: "bg-accent" },
    { label: "Working on it", value: working, bar: "bg-accent/35", dot: "bg-accent/35" },
    { label: "Not started", value: notStarted, bar: "bg-line", dot: "bg-line" },
  ];
  const done = c.students ? Math.round(((c.turned_in + c.returned) / c.students) * 100) : 0;
  return (
    <section className={CARD + " p-5"} aria-labelledby="progress-title">
      <SectionTitle icon={Users} id="progress-title">Class progress</SectionTitle>
      <div className="mt-4 flex items-end justify-between gap-2">
        <div>
          <div className="text-3xl font-semibold tabular-nums text-fg">{done}%</div>
          <div className="text-[11px] text-fg-muted">turned in ({c.turned_in + c.returned} of {c.students})</div>
        </div>
        {c.turned_in > 0 && (
          <span className="inline-flex items-center gap-1 rounded-full bg-ok/10 px-2 py-0.5 text-[11px] font-semibold text-ok">
            <Inbox size={11} aria-hidden="true" /> {c.turned_in} to grade
          </span>
        )}
      </div>
      <div className="mt-3 flex h-2 gap-0.5 overflow-hidden rounded-full bg-overlay" role="img"
        aria-label={parts.map((p) => `${p.label}: ${p.value}`).join(", ")}>
        {c.students > 0 && parts.map((p) => p.value > 0 && (
          <span key={p.label} className={p.bar} style={{ width: `${(p.value / c.students) * 100}%` }} />
        ))}
      </div>
      <ul className="mt-3 space-y-1.5 text-xs">
        {parts.map((p) => (
          <li key={p.label} className="flex items-center gap-2">
            <span className={"h-2 w-2 rounded-full " + p.dot} aria-hidden="true" />
            <span className="flex-1 text-fg-muted">{p.label}</span>
            <span className="font-medium tabular-nums text-fg">{p.value}</span>
          </li>
        ))}
      </ul>
      {assignment.status === "draft" && (
        <p className="mt-3 rounded-md bg-warn/10 px-3 py-2 text-[11px] text-warn">Publish it so students can start.</p>
      )}
    </section>
  );
}

// ── Student ──────────────────────────────────────────────────────────────────

function MyWork({ assignment, archived, onChange }: {
  assignment: Assignment;
  archived: boolean;
  onChange: (sub: Submission) => void;
}) {
  const router = useRouter();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sub = assignment.my_submission;
  const state = submissionStateOf(assignment);
  const hasLab = Boolean(sub?.lab_id);
  const pct = sub?.returned_at ? percentOf(sub.grade, assignment.points) : null;
  const due = dueFor(assignment);
  const block = turnInBlock(assignment);
  const left = sub?.turn_ins_left ?? null;
  // Graded as missing work without ever having had a lab.
  const neverStarted = Boolean(sub && !hasLab && sub.returned_at && sub.status === "in_progress");

  async function run(action: () => Promise<Submission>, then?: (s: Submission) => void) {
    setBusy(true);
    setError(null);
    try {
      const updated = await action();
      onChange(updated);
      then?.(updated);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function turnIn() {
    const late = Boolean(due && new Date(due).getTime() < Date.now());
    const last = left === 1;
    const ok = await confirm({
      title: `Turn in ${assignment.title}?`,
      message: (late
        ? "It's past the due date, so it will be marked late. "
        : "Your instructor will see your lab as it is now. ") +
        (last
          ? "This is your last turn-in: you can't unsubmit it or turn it in again."
          : "Your lab is locked until you unsubmit it or your instructor returns it."),
      confirmLabel: "Turn in",
      tone: late || last ? "warning" : "accent",
      from: { label: sub?.lab_name ?? "My lab", icon: FlaskConical },
      to: { label: "Instructor", icon: UserRound },
      log: `%ASSIGN-5-TURNED_IN: ${assignment.title}${late ? " (late)" : ""}`,
    });
    if (ok) await run(() => submitAssignment(assignment.id));
  }

  async function unsubmit() {
    const late = Boolean(due && new Date(due).getTime() < Date.now());
    const warnings = [
      late && (sub?.late
        ? "Your work counts as missing until you turn it in again."
        : "You turned this in on time. If you unsubmit it now it counts as missing, and turning it in again marks it late."),
      !late && due && !assignment.accept_late &&
        `Turn it in again before ${formatDue(due)}: the assignment closes then and doesn't take late work.`,
      left !== null && `You can turn it in ${left === 1 ? "one more time" : `${left} more times`}.`,
    ].filter(Boolean);
    const ok = !warnings.length || await confirm({
      title: `Unsubmit ${assignment.title}?`,
      message: warnings.join(" "),
      confirmLabel: "Unsubmit",
      cancelLabel: "Keep it turned in",
      tone: "warning",
      from: { label: "Instructor", icon: UserRound },
      to: { label: sub?.lab_name ?? "My lab", icon: FlaskConical },
      log: `%ASSIGN-4-UNSUBMIT: ${assignment.title} taken back`,
    });
    if (ok) await run(() => unsubmitAssignment(assignment.id));
  }

  async function reset() {
    const ok = await confirm({
      title: "Reset your lab?",
      message: "You get a fresh copy of the starting lab to work in. Your current lab isn't deleted: it stays in your labs, " +
        "named “(before reset)”. If it's running, it stops. Results from earlier checks are cleared.",
      confirmLabel: "Reset lab",
      tone: "warning",
      from: { label: sub?.lab_name ?? "My lab", icon: FlaskConical },
      to: { label: "Starting lab", icon: RotateCcw },
      log: `%ASSIGN-4-RESET: ${assignment.title} lab reset`,
    });
    if (ok) await run(() => resetMyLab(assignment.id));
  }

  const steps = [
    { label: "Start", done: Boolean(sub && !neverStarted) },
    { label: "Build", done: Boolean(sub && hasLab) },
    { label: "Turn in", done: state === "submitted" || state === "returned" },
    { label: "Graded", done: state === "returned" },
  ];

  return (
    <section className={CARD + " overflow-hidden"} aria-labelledby="my-work-title">
      <div className="p-5">
        <SectionTitle icon={FlaskConical} id="my-work-title" aside={<StateChip state={state} late={sub?.late} />}>
          Your work
        </SectionTitle>

        <ol className="mt-4 grid grid-cols-4 gap-1" aria-label="Progress">
          {steps.map((s, i) => (
            <li key={s.label} className="flex flex-col gap-1">
              <span className={"h-1 rounded-full " + (s.done ? "bg-accent" : "bg-overlay")} aria-hidden="true" />
              <span className={"text-[10px] font-medium " + (s.done ? "text-fg" : "text-fg-subtle")}>
                <span className="sr-only">Step {i + 1}: </span>{s.label}{s.done && <span className="sr-only"> (done)</span>}
              </span>
            </li>
          ))}
        </ol>

        {sub?.returned_at && (
          <div className="mt-4 rounded-lg border border-line bg-overlay/50 p-4">
            <div className="text-[11px] font-semibold uppercase tracking-wide text-fg-muted">Grade</div>
            <div className="mt-0.5 flex items-baseline gap-1.5">
              <span className={"text-3xl font-semibold tabular-nums " + scoreTone(pct)}>{sub.grade ?? "—"}</span>
              <span className="text-sm text-fg-muted">/ {assignment.points}</span>
              {pct !== null && <span className="ml-auto text-sm font-medium tabular-nums text-fg-muted">{pct}%</span>}
            </div>
            <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-line/60">
              <div className={"h-full rounded-full " + scoreBar(pct)} style={{ width: `${pct ?? 0}%` }} />
            </div>
          </div>
        )}

        <div className="mt-4 space-y-1 text-[13px] leading-relaxed text-fg-muted">
          {sub?.returned_at && state === "missing" && sub.turn_ins === 0 && (
            <p>You haven&apos;t turned this in, so it was graded as missing work.</p>
          )}
          {!block && !sub && <p>Start the assignment to get your own copy of the lab to work in.</p>}
          {!block && sub && !hasLab && (
            <p>{neverStarted ? "Start the assignment to get your own copy of the lab."
              : "Your lab for this assignment was deleted. Start again to get a fresh copy."}</p>
          )}
          {!block && sub && hasLab && state !== "submitted" && state !== "returned" && (
            <p>Work in <span className="font-medium text-fg">{sub.lab_name}</span>, save it, then turn it in.</p>
          )}
          {state === "submitted" && sub && (
            <p>
              Turned in {formatWhen(sub.submitted_at)}{sub.late ? " (late)" : ""}. Your lab is locked while your
              instructor reviews it.{!block && " Unsubmit if you need to change something."}
            </p>
          )}
          {state === "returned" && sub && (
            <p>Returned {formatWhen(sub.returned_at)}.{!block && " You can keep working and turn it in again."}</p>
          )}
          {!archived && block === "closed" && (
            <p>
              This assignment closed {formatDue(due)}
              {state === "submitted" ? ", so your work stays turned in." : " and doesn't take late work."}
            </p>
          )}
          {!archived && block === "limit" && (
            <p>You&apos;ve used all your turn-ins. Ask your instructor if you need another one.</p>
          )}
          {!archived && !block && state === "missing" && <p>It&apos;s past the due date, so it will be marked late.</p>}
          {!archived && !block && left !== null && sub!.turn_ins > 0 && (
            <p>You can turn it in <span className="font-medium text-fg">{left === 1 ? "one more time" : `${left} more times`}</span>.</p>
          )}
          {archived && <p className="text-xs text-warn">This course is archived, so your work can&apos;t change.</p>}
        </div>
      </div>

      {!archived && (hasLab || !block) && (
        <div className="flex flex-col gap-2 border-t border-line bg-overlay/40 p-4">
          {(!sub || !hasLab) ? (
            <Button disabled={busy} loading={busy} className="w-full" data-ripple
              onClick={() => void run(() => startAssignment(assignment.id), (s) => s.lab_id && router.push(workspaceHref(s.lab_id)))}>
              <Play size={14} aria-hidden="true" /> {sub && !neverStarted ? "Start again" : "Start assignment"}
            </Button>
          ) : (
            <>
              {state !== "submitted" && !block && (
                <Button disabled={busy} onClick={() => void turnIn()} className="w-full" data-ripple>
                  <Send size={14} aria-hidden="true" /> {state === "returned" ? "Turn in again" : "Turn in"}
                </Button>
              )}
              <Button as="a" variant="secondary" href={workspaceHref(sub.lab_id!)} className="w-full" data-ripple>
                <ExternalLink size={14} aria-hidden="true" /> {sub.locked ? "View my lab" : "Open my lab"}
              </Button>
              {state === "submitted" && !block && (
                <Button variant="ghost" disabled={busy} onClick={() => void unsubmit()}
                  className="w-full" data-ripple>
                  <Undo2 size={14} aria-hidden="true" /> Unsubmit
                </Button>
              )}
              {state !== "submitted" && (
                <Button variant="ghost" size="sm" disabled={busy} onClick={() => void reset()}
                  className="w-full text-fg-muted" data-ripple title="Start over from the starting lab (your current lab is kept)">
                  <RotateCcw size={13} aria-hidden="true" /> Reset lab
                </Button>
              )}
            </>
          )}
          {error && <p role="alert" className="text-xs text-danger">{error}</p>}
        </div>
      )}
    </section>
  );
}

function MyChecks({ assignment, submission, archived, onChange }: {
  assignment: Assignment;
  submission: Submission;
  archived: boolean;
  onChange: (sub: Submission) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const total = assignment.checks.reduce((sum, c) => sum + c.points, 0);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      onChange(await checkMyWork(assignment.id));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className={CARD + " space-y-3 p-5"} aria-labelledby="my-checks-title">
      <SectionTitle icon={Gauge} id="my-checks-title"
        aside={assignment.checks_visible && !archived && (
          <Button size="sm" variant="secondary" disabled={busy} loading={busy} onClick={() => void run()} data-ripple>
            <RefreshCw size={13} aria-hidden="true" /> Check my work
          </Button>
        )}>
        Automatic checks <span className="font-normal text-fg-muted">· {assignment.checks.length}, {total} pts</span>
      </SectionTitle>
      <p className="text-xs leading-relaxed text-fg-muted">
        {assignment.checks_visible
          ? <>The checks run on your <strong className="text-fg">saved</strong> lab: save it in the workspace, and run{" "}
              <code className="rounded border border-line bg-overlay px-1 font-mono">write memory</code> on routers and
              switches first. They run again when you turn it in.</>
          : "Your instructor's checks run on your saved lab when you turn it in. You'll see the results when your work is returned."}
      </p>
      {submission.checked_at ? (
        <CheckResults assignment={assignment} submission={submission} />
      ) : assignment.checks_visible && (
        <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line text-sm text-fg">
          {assignment.checks.map((c) => (
            <li key={c.id} className="flex items-center gap-2 px-3 py-2">
              <span className="h-1.5 w-1.5 shrink-0 rounded-full bg-fg-subtle" aria-hidden="true" />
              <span className="flex-1">{c.label}</span>
              <span className="text-xs tabular-nums text-fg-muted">{c.points} pts</span>
            </li>
          ))}
        </ul>
      )}
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </section>
  );
}

// ── Instructor: every student's work ─────────────────────────────────────────

type Filter = "all" | "review" | "returned" | "waiting";

const FILTERS: { value: Filter; label: string; match: (s: SubmissionState) => boolean }[] = [
  { value: "all", label: "All", match: () => true },
  { value: "review", label: "To grade", match: (s) => s === "submitted" },
  { value: "returned", label: "Returned", match: (s) => s === "returned" },
  { value: "waiting", label: "Not turned in", match: (s) => s === "not_started" || s === "in_progress" || s === "missing" },
];

const ROW_BTN =
  "inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-fg transition-colors hover:border-accent hover:bg-overlay";

function Submissions({ assignment, onChanged }: { assignment: Assignment; onChanged: () => void }) {
  const confirm = useConfirm();
  const [zeroing, setZeroing] = useState(false);
  const [rows, setRows] = useState<Submission[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
  const [query, setQuery] = useState("");
  const [reviewing, setReviewing] = useState<Submission | null>(null);
  const [extending, setExtending] = useState<Submission | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setRows(await listSubmissions(assignment.id));
    } catch (err) {
      setError(errorText(err));
    }
  }, [assignment.id]);

  useEffect(() => { void load(); }, [load]);

  const counts = useMemo(() => Object.fromEntries(
    FILTERS.map((f) => [f.value, (rows ?? []).filter((r) => f.match(r.state)).length])), [rows]);
  const q = query.trim().toLowerCase();
  const shown = (rows ?? []).filter((r) => FILTERS.find((f) => f.value === filter)!.match(r.state))
    .filter((r) => !q || r.student.full_name.toLowerCase().includes(q) || r.student.email.toLowerCase().includes(q));
  // The grading queue: turned in and waiting, oldest first.
  const queue = (rows ?? []).filter((r) => r.state === "submitted")
    .sort((a, b) => (a.submitted_at ?? "").localeCompare(b.submitted_at ?? ""));
  const hasChecks = assignment.checks.length > 0;
  const ungraded = assignment.status === "published"
    ? (rows ?? []).filter((r) => r.state === "missing" && r.grade === null).length : 0;

  async function zeroMissing() {
    const who = `${ungraded} student${ungraded === 1 ? "" : "s"}`;
    const ok = await confirm({
      title: `Give ${who} a 0?`,
      message: "Their work is missing and has no grade, so it doesn't count in their total yet. They're told about the grade. " +
        (assignment.accept_late
          ? "They can still turn it in late, and you can change the grade then."
          : "You can change a grade later, or give someone an extension."),
      confirmLabel: "Give a 0",
      tone: "warning",
      from: { label: "Missing work", icon: Inbox },
      to: { label: "Gradebook", icon: Gauge },
      details: [{ label: "Students", value: ungraded }, { label: "Grade", value: `0/${assignment.points}` }],
      log: `%ASSIGN-4-MISSING: ${who} graded 0/${assignment.points}`,
    });
    if (!ok) return;
    setZeroing(true);
    try {
      await gradeMissing(assignment.id);
      await load();
      onChanged();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setZeroing(false);
    }
  }

  function replace(updated: Submission) {
    setRows((list) => (list ?? []).map((r) => (r.student.id === updated.student.id ? updated : r)));
  }

  async function resetLab(row: Submission) {
    const who = row.student.full_name || row.student.email;
    const ok = await confirm({
      title: `Reset ${who}'s lab?`,
      message: `${who} gets a fresh copy of the starting lab. Their current lab isn't deleted: it stays in their labs, ` +
        "named “(before reset)”. If it's running, it stops. Check results are cleared; the grade and turn-ins stay. " +
        "They're told about it.",
      confirmLabel: "Reset lab",
      tone: "warning",
      from: { label: row.lab_name ?? "Their lab", icon: FlaskConical },
      to: { label: "Starting lab", icon: RotateCcw },
      log: `%ASSIGN-4-RESET: ${who}'s lab reset`,
    });
    if (!ok) return;
    setError(null);
    try {
      replace(await resetStudentLab(assignment.id, row.student.id));
    } catch (err) {
      setError(errorText(err));
    }
  }

  return (
    <section className={CARD} aria-labelledby="subs-title">
      <div className="flex flex-col gap-3 border-b border-line p-4 sm:p-5">
        <SectionTitle icon={Users} id="subs-title"
          aside={
            <>
              {ungraded > 0 && (
                <Button size="sm" variant="secondary" disabled={zeroing} loading={zeroing} onClick={() => void zeroMissing()}
                  title="Missing work doesn't count in a student's total until it has a grade" data-ripple>
                  Give 0 to {ungraded} missing
                </Button>
              )}
              {queue.length > 0 && (
                <Button size="sm" onClick={() => setReviewing(queue[0])} data-ripple>
                  <CheckCircle2 size={13} aria-hidden="true" /> Start grading
                  <span className="rounded-full bg-white/20 px-1.5 text-[10px] tabular-nums">{queue.length}</span>
                </Button>
              )}
            </>
          }>
          Student work
        </SectionTitle>
        <div className="flex flex-col gap-2 md:flex-row md:items-center">
          <div role="tablist" aria-label="Filter student work"
            className="inline-flex max-w-full overflow-x-auto rounded-lg border border-line bg-overlay p-0.5">
            {FILTERS.map((f) => (
              <button key={f.value} role="tab" aria-selected={filter === f.value} onClick={() => setFilter(f.value)}
                className={"whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition-colors " +
                  (filter === f.value ? "bg-panel text-fg shadow-sm" : "text-fg-muted hover:text-fg")}>
                {f.label}{" "}
                <span className={"ml-0.5 rounded-full px-1.5 text-[10px] tabular-nums " +
                  (f.value === "review" && counts.review ? "bg-ok/15 text-ok" : "text-fg-subtle")}>
                  {counts[f.value] ?? 0}
                </span>
              </button>
            ))}
          </div>
          <label className="relative md:ml-auto md:w-60">
            <span className="sr-only">Search students</span>
            <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search students"
              className="w-full rounded-md border border-line bg-panel py-1.5 pl-8 pr-2 text-[13px] text-fg outline-none focus:border-accent" />
          </label>
        </div>
      </div>

      {error ? (
        <p role="alert" className="py-8 text-center text-sm text-danger">
          {error} <button className="underline" onClick={() => void load()}>Retry</button>
        </p>
      ) : rows === null ? (
        <div className="space-y-2 p-4" aria-busy="true">
          {[0, 1, 2].map((i) => <div key={i} className="h-12 animate-pulse rounded-md bg-overlay" />)}
        </div>
      ) : rows.length === 0 ? (
        <div className="px-4 py-12 text-center">
          <Users size={20} className="mx-auto text-fg-subtle" aria-hidden="true" />
          <p className="mt-2 text-sm font-medium text-fg">No students in this course yet</p>
          <p className="text-xs text-fg-muted">Their work shows up here once they join and start.</p>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line bg-overlay/50 text-left text-[11px] uppercase tracking-wide text-fg-muted">
                <th className="py-2 pl-4 pr-3 font-medium sm:pl-5">Student</th>
                <th className="py-2 pr-3 font-medium">Status</th>
                <th className="hidden py-2 pr-3 font-medium whitespace-nowrap md:table-cell">Turned in</th>
                {hasChecks && <th className="py-2 pr-3 font-medium">Checks</th>}
                <th className="py-2 pr-3 text-right font-medium">Grade</th>
                <th className="py-2 pr-4 font-medium sm:pr-5"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {shown.map((r) => {
                const name = r.student.full_name || r.student.email;
                const checkPct = percentOf(r.check_score, r.check_total ?? 0);
                const gradePct = percentOf(r.grade, assignment.points);
                return (
                  <tr key={r.student.id} className="transition-colors hover:bg-overlay/50">
                    <td className="py-3 pl-4 pr-3 sm:pl-5">
                      <div className="flex items-center gap-3">
                        <Avatar name={name} />
                        <div className="min-w-0">
                          <div className="truncate font-medium text-fg">{name}</div>
                          <div className="truncate text-xs text-fg-muted">{r.student.email}</div>
                        </div>
                      </div>
                    </td>
                    <td className="py-3 pr-3">
                      <StateChip state={r.state} late={r.late} />
                      {r.extension_due_at && (
                        <div className="mt-1 flex items-center gap-1 whitespace-nowrap text-[11px] text-warn"
                          title={`Extended to ${formatDue(r.extension_due_at)}`}>
                          <CalendarClock size={11} aria-hidden="true" /> Due {formatWhen(r.extension_due_at)}
                        </div>
                      )}
                    </td>
                    <td className="hidden py-3 pr-3 whitespace-nowrap text-xs text-fg-muted md:table-cell">
                      {formatWhen(r.submitted_at)}
                      {(r.turn_ins > 1 || (r.turn_ins > 0 && r.turn_ins_left === 0)) && (
                        <div className="text-[11px] text-fg-subtle">
                          {r.turn_ins === 1 ? "Once" : `${r.turn_ins} times`}
                          {r.turn_ins_left !== null && `, ${r.turn_ins_left || "none"} left`}
                        </div>
                      )}
                    </td>
                    {hasChecks && (
                      <td className="py-3 pr-3">
                        {r.checked_at ? (
                          <div className="w-24" title={`Checked ${formatWhen(r.checked_at)}`}>
                            <div className={"text-xs font-medium tabular-nums " + scoreTone(checkPct)}>
                              {r.check_score}/{r.check_total}
                            </div>
                            <div className="mt-1 h-1 overflow-hidden rounded-full bg-overlay">
                              <div className={"h-full rounded-full " + scoreBar(checkPct)} style={{ width: `${checkPct ?? 0}%` }} />
                            </div>
                          </div>
                        ) : <span className="text-xs text-fg-subtle">Not run</span>}
                      </td>
                    )}
                    <td className="py-3 pr-3 text-right tabular-nums">
                      {r.grade !== null ? (
                        <span className="inline-flex items-baseline gap-0.5 rounded-md bg-overlay px-2 py-0.5">
                          <span className={"font-semibold " + scoreTone(gradePct)}>{r.grade}</span>
                          <span className="text-xs text-fg-muted">/{assignment.points}</span>
                        </span>
                      ) : <span className="text-fg-subtle">—</span>}
                    </td>
                    <td className="py-3 pr-4 sm:pr-5">
                      <div className="flex justify-end gap-1.5">
                        {assignment.due_at && (r.status !== "returned" || !assignment.accept_late) && (
                          <button type="button" data-ripple onClick={() => setExtending(r)} className={ROW_BTN}
                            aria-label={`${r.extension_due_at ? "Change the extension for" : "Give more time to"} ${name}`}
                            title={r.extension_due_at ? "Change or remove this student's extension" : "Give this student more time"}>
                            <CalendarClock size={12} aria-hidden="true" />
                            <span className="hidden lg:inline">{r.extension_due_at ? "Extended" : "Extend"}</span>
                          </button>
                        )}
                        {r.lab_id && (
                          <a href={workspaceHref(r.lab_id)} target="_blank" rel="noreferrer" data-ripple className={ROW_BTN}
                            aria-label={`Open ${name}'s lab`} title="Open the student's lab in the workspace (read-only)">
                            <ExternalLink size={12} aria-hidden="true" /> <span className="hidden lg:inline">Lab</span>
                          </a>
                        )}
                        {r.lab_id && r.status !== "submitted" && (
                          <button type="button" data-ripple onClick={() => void resetLab(r)} className={ROW_BTN}
                            aria-label={`Reset ${name}'s lab`} title="Give this student a fresh copy of the starting lab (their lab is kept)">
                            <RotateCcw size={12} aria-hidden="true" />
                          </button>
                        )}
                        {(r.status === "submitted" || r.status === "returned" ||
                          (r.state === "missing" && assignment.status === "published")) && (
                          <button type="button" data-ripple onClick={() => setReviewing(r)}
                            className={r.status === "submitted"
                              ? "inline-flex items-center gap-1 rounded-md border border-accent bg-accent px-2.5 py-1 text-xs font-semibold text-white hover:bg-accent-strong"
                              : ROW_BTN}>
                            {r.status === "submitted" ? <CheckCircle2 size={12} aria-hidden="true" /> : <Pencil size={12} aria-hidden="true" />}
                            {r.status === "submitted" || r.grade === null ? "Grade" : "Regrade"}
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
              {shown.length === 0 && (
                <tr>
                  <td colSpan={hasChecks ? 6 : 5} className="py-10 text-center text-sm text-fg-muted">
                    {q ? <>No students match “{query}”.</> : filter === "review" ? "Nothing waiting for a grade." : "Nothing here."}
                  </td>
                </tr>
              )}
            </tbody>
          </table>
        </div>
      )}

      {extending && (
        <ExtensionDialog assignment={assignment} row={extending} onClose={() => setExtending(null)}
          onChanged={(result) => {
            setRows((list) => (list ?? []).map((r) => (r.student.id === extending.student.id ? { ...r, ...result, student: r.student } : r)));
            setExtending(null);
          }} />
      )}

      {reviewing && (
        <GradeDialog key={reviewing.student.id} assignment={assignment} submission={reviewing}
          queue={reviewing.state === "missing" ? [] : queue.filter((r) => r.student.id !== reviewing.student.id)}
          onClose={() => setReviewing(null)}
          onChecked={(updated) => { replace(updated); setReviewing(updated); }}
          onReturned={(updated, next) => {
            replace(updated);
            setReviewing(next);
            onChanged();
          }}
          onSkip={(next) => setReviewing(next)} />
      )}
    </section>
  );
}

function GradeDialog({ assignment, submission, queue, onClose, onReturned, onChecked, onSkip }: {
  assignment: Assignment;
  submission: Submission;
  /** Other work waiting for a grade, oldest first. */
  queue: Submission[];
  onClose: () => void;
  /** With the next work to grade when the instructor goes on to it. */
  onReturned: (s: Submission, next: Submission | null) => void;
  onChecked: (s: Submission) => void;
  onSkip: (next: Submission) => void;
}) {
  const missing = submission.state === "missing";
  const closed = isClosed(assignment, submission.due_at);
  // Not graded yet: start from the grade the checks suggest, or 0 for missing work.
  const [grade, setGrade] = useState(
    submission.grade !== null ? String(submission.grade)
      : missing ? "0" : submission.suggested_grade !== null ? String(submission.suggested_grade) : "");
  const [checking, setChecking] = useState(false);
  const [feedback, setFeedback] = useState(submission.feedback);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [another, setAnother] = useState(false);
  const [busy, setBusy] = useState<"return" | "next" | null>(null);
  const name = submission.student.full_name || submission.student.email;
  const next = queue[0] ?? null;
  const value = grade.trim() === "" ? null : Number(grade);
  const pct = value !== null && Number.isFinite(value) ? percentOf(Math.max(0, Math.min(value, assignment.points)), assignment.points) : null;

  async function recheck() {
    setChecking(true);
    setErrors({});
    try {
      const updated = await rerunChecks(assignment.id, submission.student.id);
      onChecked(updated);
      if (submission.grade === null && updated.suggested_grade !== null) setGrade(String(updated.suggested_grade));
    } catch (err) {
      setErrors({ form: errorText(err) });
    } finally {
      setChecking(false);
    }
  }

  async function save(andNext: boolean) {
    if (value === null && missing) {
      setErrors({ grade: "Enter a grade for the missing work." });
      return;
    }
    if (value !== null && (!Number.isInteger(value) || value < 0 || value > assignment.points)) {
      setErrors({ grade: `Enter a whole number from 0 to ${assignment.points}, or leave it empty.` });
      return;
    }
    setBusy(andNext ? "next" : "return");
    setErrors({});
    try {
      const updated = await returnSubmission(assignment.id, submission.student.id, {
        grade: value, feedback, ...(another ? { allow_resubmit: true } : {}),
      });
      onReturned(updated, andNext ? next : null);
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
      setBusy(null);
    }
  }

  const quick = [
    ...(submission.suggested_grade !== null ? [{ label: `Checks: ${submission.suggested_grade}`, value: submission.suggested_grade }] : []),
    { label: `Full: ${assignment.points}`, value: assignment.points },
    { label: "0", value: 0 },
  ];

  return (
    <DialogFrame title={`Grade ${assignment.title}`} icon={CheckCircle2} onClose={onClose} wide="xl"
      onSubmit={(e) => { e.preventDefault(); void save(false); }}
      submit={
        <>
          {next && (
            <button type="button" onClick={() => onSkip(next)} disabled={busy !== null}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1.5 text-xs text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-60">
              <SkipForward size={12} aria-hidden="true" /> Skip
            </button>
          )}
          <button type="submit" disabled={busy !== null} data-ripple
            className={"rounded-md border px-3 py-1.5 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-60 " +
              (next ? "border-line bg-surface text-fg hover:bg-overlay" : "border-accent bg-accent text-white hover:bg-accent-strong")}>
            {missing ? (busy ? "Saving…" : "Save grade") : busy === "return" ? "Returning…" : "Return to student"}
          </button>
          {next && (
            <button type="button" onClick={() => void save(true)} disabled={busy !== null} data-ripple
              className="inline-flex items-center gap-1 rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white hover:bg-accent-strong disabled:cursor-not-allowed disabled:opacity-60">
              {busy === "next" ? "Returning…" : <>Return &amp; next <ChevronRight size={12} aria-hidden="true" /></>}
            </button>
          )}
        </>
      }>
      <div className="flex flex-wrap items-center gap-3 rounded-lg border border-line bg-overlay/50 px-3 py-2.5">
        <Avatar name={name} size="lg" />
        <div className="min-w-0 flex-1">
          <div className="truncate text-sm font-semibold text-fg">{name}</div>
          <div className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-fg-muted">
            <StateChip state={submission.state} late={submission.late} />
            <span>{missing ? `Was due ${formatWhen(submission.due_at)}` : `Turned in ${formatWhen(submission.submitted_at)}`}</span>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {queue.length > 0 && (
            <span className="inline-flex items-center gap-1 text-[11px] text-fg-muted" title="Other work waiting for a grade">
              {queue.length} more to grade
            </span>
          )}
          {submission.lab_id && (
            <a href={workspaceHref(submission.lab_id)} target="_blank" rel="noreferrer" data-ripple
              className="inline-flex items-center gap-1 rounded-md border border-line bg-panel px-2 py-1 text-xs font-medium text-fg hover:border-accent">
              <ExternalLink size={12} aria-hidden="true" /> Open their lab
            </a>
          )}
        </div>
      </div>

      <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_14rem]">
        <div className="min-w-0 space-y-2">
          <div className="flex items-center gap-2">
            <span className={LABEL + " flex-1"}>Automatic checks</span>
            {assignment.checks.length > 0 && submission.lab_id && (
              <button type="button" onClick={() => void recheck()} disabled={checking} data-ripple
                className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-fg hover:bg-overlay disabled:opacity-60">
                <RefreshCw size={12} className={checking ? "animate-spin" : ""} aria-hidden="true" />
                {checking ? "Checking…" : submission.checked_at ? "Run again" : "Run checks"}
              </button>
            )}
          </div>
          {!submission.lab_id ? (
            <p className="rounded-lg border border-dashed border-line px-3 py-4 text-center text-xs text-fg-muted">
              {missing ? "This student has no lab for this assignment." : "The student has deleted the lab since."}
            </p>
          ) : assignment.checks.length === 0 ? (
            <p className="rounded-lg border border-dashed border-line px-3 py-4 text-center text-xs text-fg-muted">
              This assignment has no automatic checks. Open the lab to look at the student&apos;s work.
            </p>
          ) : submission.checked_at ? (
            <div className="max-h-72 overflow-y-auto">
              <CheckResults assignment={assignment} submission={submission} devices={assignment.starter_devices} />
            </div>
          ) : (
            <p className="rounded-lg border border-dashed border-line px-3 py-4 text-center text-xs text-fg-muted">
              The checks haven&apos;t run on this lab yet.
            </p>
          )}
        </div>

        <div className="space-y-2">
          <label htmlFor="grade-input" className={LABEL}>Grade</label>
          <div className="rounded-lg border border-line p-3">
            <div className="flex items-baseline gap-1.5">
              <input id="grade-input" type="number" min={0} max={assignment.points} value={grade} autoFocus
                onChange={(e) => { setGrade(e.target.value); setErrors({}); }}
                className={FIELD + " w-24 text-center text-xl font-semibold tabular-nums"}
                aria-invalid={errors.grade ? true : undefined} />
              <span className="text-sm text-fg-muted">/ {assignment.points}</span>
              <span className={"ml-auto text-sm font-semibold tabular-nums " + scoreTone(pct)}>{pct === null ? "" : `${pct}%`}</span>
            </div>
            <div className="mt-2.5 h-1.5 overflow-hidden rounded-full bg-overlay">
              <div className={"h-full rounded-full transition-all " + scoreBar(pct)} style={{ width: `${pct ?? 0}%` }} />
            </div>
            <div className="mt-2.5 flex flex-wrap gap-1">
              {quick.map((q) => (
                <button key={q.label} type="button" onClick={() => { setGrade(String(q.value)); setErrors({}); }}
                  className={"rounded-full border px-2 py-0.5 text-[11px] transition-colors " +
                    (grade === String(q.value) ? "border-accent bg-accent-subtle text-accent" : "border-line text-fg-muted hover:text-fg")}
                  title={q.label.startsWith("Checks") ? "The checks' points scaled to the assignment's points" : undefined}>
                  {q.label}
                </button>
              ))}
            </div>
          </div>
          {errors.grade && <p role="alert" className="text-[11px] text-danger">{errors.grade}</p>}
        </div>
      </div>

      <MarkdownField label={<>Feedback <span className="font-normal normal-case">(optional)</span></>}
        value={feedback} onChange={setFeedback} rows={5} maxLength={5000}
        placeholder="What went well, what to fix. The student sees this with the grade."
        hint={<>Markdown works: lists, `code` and ``` configuration blocks.</>} />
      {!missing && submission.turn_ins_left === 0 && (
        <label className="flex items-start gap-2 text-xs text-fg">
          <input type="checkbox" className="mt-0.5" checked={another} onChange={(e) => setAnother(e.target.checked)} />
          <span>
            Let {name} turn it in one more time
            <span className="block text-[11px] text-fg-muted">
              They&apos;ve used all their turn-ins ({submission.turn_ins}).
            </span>
          </span>
        </label>
      )}
      <p className="text-[11px] text-fg-muted">
        {missing
          ? <>{name} sees the grade and feedback, and it counts in their total. {closed
              ? "The assignment is closed for them; give an extension if you still want their work."
              : "They can still turn it in late, and you can grade it again then."}</>
          : closed
            ? <>{name} sees the grade and feedback. The assignment is closed for them, so they need an extension to turn it in again.</>
            : submission.turn_ins_left === 0 && !another
              ? <>{name} sees the grade and feedback, but can&apos;t turn it in again.</>
              : <>Returning hands the lab back: {name} sees the grade and feedback and can keep working and turn it in again.</>}
      </p>
      {errors.form && <p role="alert" className="text-xs text-danger">{errors.form}</p>}
    </DialogFrame>
  );
}
