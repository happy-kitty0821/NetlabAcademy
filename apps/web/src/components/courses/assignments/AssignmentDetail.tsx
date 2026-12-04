"use client";

/**
 * /courses/<course>/assignments/<assignment>
 *
 * Students: the instructions and their own work — start (get a copy of the
 * starting lab), open it in the workspace, turn it in, unsubmit, and see the
 * grade and feedback once it's returned.
 *
 * Instructors and admins: edit / publish / delete the assignment, and every
 * student's work, with a review dialog to grade it and hand it back.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  ArrowLeft, CalendarClock, CheckCircle2, ClipboardList, CopyPlus, ExternalLink, FlaskConical, Gauge,
  MessageSquareText, Pencil, Play, RefreshCw, Send, Trash2, Undo2, UserRound,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import {
  assignmentHref, checkMyWork, deleteAssignment, dueFor, dueRelative, formatDue, formatWhen, getAssignment, listSubmissions,
  rerunChecks, returnSubmission, startAssignment, submissionStateOf, submitAssignment,
  unsubmitAssignment, updateAssignment, workspaceHref,
  type Assignment, type Submission, type SubmissionState,
} from "@/lib/assignments-api";
import { getCourse, type Course } from "@/lib/courses-api";
import { errorText, fieldErrors } from "@/lib/users-api";
import { AssignmentFormDialog } from "./AssignmentFormDialog";
import { DuplicateDialog, ExtensionDialog } from "./AssignmentTools";
import { CheckResults, ChecksEditor } from "./Checks";
import { StateChip } from "./StateChip";

type Notice = { kind: "ok" | "error"; text: string } | null;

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
        <ClipboardList size={22} className="text-fg-subtle" aria-hidden="true" />
        <p className="text-sm font-medium text-fg">Assignment not found</p>
        <p className="text-xs text-fg-muted">It may have been deleted, or it isn&apos;t published yet.</p>
        <Button as="a" size="sm" variant="secondary" href={`/courses/${courseId}`}>Back to the course</Button>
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
      <div className="mx-auto max-w-5xl space-y-4" aria-busy="true">
        <div className="h-40 animate-pulse rounded-xl bg-overlay" />
        <div className="h-64 animate-pulse rounded-xl bg-overlay" />
      </div>
    );
  }

  const manager = course.can_manage;
  const draft = assignment.status === "draft";
  // A student's own due date: an extension's, if they have one.
  const due = dueFor(assignment);
  const extended = Boolean(!manager && assignment.my_due_at && assignment.my_due_at !== assignment.due_at);
  const overdue = Boolean(due && new Date(due).getTime() < Date.now());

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

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <Link href={`/courses/${courseId}`} className="inline-flex items-center gap-1 text-xs text-fg-muted hover:text-fg">
        <ArrowLeft size={13} aria-hidden="true" /> {course.name}
      </Link>

      <section className="rounded-xl border border-line bg-panel p-5">
        <div className="flex flex-col gap-4 sm:flex-row sm:flex-wrap sm:items-start sm:justify-between">
          <div className="min-w-0 flex-1 space-y-2">
            <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
              <span className="inline-flex items-center gap-1 text-accent"><ClipboardList size={12} aria-hidden="true" /> Assignment</span>
              {draft && (
                <span className="rounded border border-warn/30 bg-warn/10 px-1.5 text-warn">Draft — students can&apos;t see it</span>
              )}
            </div>
            <h1 className="text-xl font-semibold text-fg">{assignment.title}</h1>
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-fg-muted">
              <span className={"inline-flex items-center gap-1.5 " + (overdue ? "text-danger" : "")}>
                <CalendarClock size={12} aria-hidden="true" />
                {due ? `Due ${formatDue(due)} (${dueRelative(due)})` : "No due date"}
              </span>
              {extended && (
                <span className="rounded border border-warn/30 bg-warn/10 px-1.5 text-[11px] font-medium text-warn"
                  title={`Everyone else: ${formatDue(assignment.due_at)}`}>
                  Extended for you
                </span>
              )}
              <span>{assignment.points} points</span>
              <span className="inline-flex items-center gap-1.5">
                <FlaskConical size={12} aria-hidden="true" />
                {assignment.starter_device_count
                  ? `Starts from ${assignment.starter_lab?.name ?? "a lab"} (${assignment.starter_device_count} devices)`
                  : "Starts from an empty canvas"}
              </span>
            </div>
          </div>
          {manager && (
            <div className="flex flex-wrap gap-2">
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => setEditing(true)}>
                <Pencil size={13} aria-hidden="true" /> Edit
              </Button>
              {draft && course.status === "active" && (
                <Button size="sm" disabled={busy} onClick={() => void publish()}>
                  <Send size={13} aria-hidden="true" /> Publish
                </Button>
              )}
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => setCopying(true)} data-ripple>
                <CopyPlus size={13} aria-hidden="true" /> Duplicate
              </Button>
              <Button size="sm" variant="danger" disabled={busy} onClick={() => void remove()}>
                <Trash2 size={13} aria-hidden="true" /> Delete
              </Button>
            </div>
          )}
        </div>
        {assignment.instructions ? (
          <div className="mt-4 whitespace-pre-line rounded-lg bg-overlay px-4 py-3 text-sm leading-relaxed text-fg">
            {assignment.instructions}
          </div>
        ) : (
          <p className="mt-3 text-xs italic text-fg-subtle">No written instructions.</p>
        )}
      </section>

      {notice && (
        <div role={notice.kind === "error" ? "alert" : "status"}
          className={"rounded-md border px-3 py-2 text-sm " +
            (notice.kind === "error" ? "border-danger bg-danger/5 text-danger" : "border-ok bg-ok/5 text-ok")}>
          {notice.text}
        </div>
      )}

      {manager && <ChecksEditor assignment={assignment} onSaved={setAssignment} />}

      {manager ? (
        <Submissions assignment={assignment} onChanged={() => void getAssignment(assignment.id).then(setAssignment)} />
      ) : (
        <MyWork assignment={assignment} archived={course.status === "archived"}
          onChange={(sub) => setAssignment((a) => (a ? { ...a, my_submission: sub } : a))} />
      )}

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
    const due = dueFor(assignment);
    const late = Boolean(due && new Date(due).getTime() < Date.now());
    const ok = await confirm({
      title: `Turn in ${assignment.title}?`,
      message: late
        ? "It's past the due date, so it will be marked late. Your lab is locked until you unsubmit it or your instructor returns it."
        : "Your instructor will see your lab as it is now. It's locked until you unsubmit it or it's returned.",
      confirmLabel: "Turn in",
      tone: late ? "warning" : "accent",
      from: { label: sub?.lab_name ?? "My lab", icon: FlaskConical },
      to: { label: "Instructor", icon: UserRound },
      log: `%ASSIGN-5-TURNED_IN: ${assignment.title}${late ? " (late)" : ""}`,
    });
    if (ok) await run(() => submitAssignment(assignment.id));
  }

  return (
    <section className="rounded-xl border border-line bg-panel p-5" aria-labelledby="my-work-title">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="my-work-title" className="flex-1 text-sm font-semibold text-fg">Your work</h2>
        <StateChip state={state} late={sub?.late} />
      </div>

      <div className="mt-4 flex flex-col gap-4 sm:flex-row sm:items-start">
        <div className="min-w-0 flex-1 space-y-1 text-sm text-fg-muted">
          {!sub && <p>Start the assignment to get your own copy of the lab to work in.</p>}
          {sub && !hasLab && <p>Your lab for this assignment was deleted. Start again to get a fresh copy.</p>}
          {sub && hasLab && state !== "submitted" && state !== "returned" && (
            <p>Work in <span className="font-medium text-fg">{sub.lab_name}</span>, save, then turn it in.</p>
          )}
          {state === "submitted" && sub && (
            <p>
              Turned in {formatWhen(sub.submitted_at)}{sub.late ? " (late)" : ""}. Your lab is locked while your
              instructor reviews it — unsubmit if you need to change something.
            </p>
          )}
          {state === "returned" && sub && (
            <p>Returned {formatWhen(sub.returned_at)}. You can keep working and turn it in again.</p>
          )}
          {archived && <p className="text-xs text-warn">This course is archived, so your work can&apos;t change.</p>}
        </div>

        {sub?.returned_at && (
          <div className="shrink-0 rounded-lg border border-violet-200 bg-violet-50 px-4 py-3 text-center">
            <div className="text-[11px] font-semibold uppercase tracking-wide text-violet-700">Grade</div>
            <div className="text-2xl font-semibold tabular-nums text-violet-800">
              {sub.grade ?? "—"}<span className="text-sm font-normal text-violet-700">/{assignment.points}</span>
            </div>
          </div>
        )}
      </div>

      {assignment.checks.length > 0 && sub && hasLab && (
        <MyChecks assignment={assignment} submission={sub} archived={archived} onChange={onChange} />
      )}

      {sub?.returned_at && sub.feedback && (
        <figure className="mt-4 rounded-lg border-l-4 border-violet-300 bg-overlay px-4 py-3">
          <figcaption className="mb-1 inline-flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
            <MessageSquareText size={12} aria-hidden="true" /> Feedback
          </figcaption>
          <blockquote className="whitespace-pre-line text-sm text-fg">{sub.feedback}</blockquote>
        </figure>
      )}

      {!archived && (
        <div className="mt-4 flex flex-wrap gap-2">
          {(!sub || !hasLab) ? (
            <Button disabled={busy} loading={busy}
              onClick={() => void run(() => startAssignment(assignment.id), (s) => s.lab_id && router.push(workspaceHref(s.lab_id)))}>
              <Play size={14} aria-hidden="true" /> {sub ? "Start again" : "Start assignment"}
            </Button>
          ) : (
            <>
              <Button as="a" variant="secondary" href={workspaceHref(sub.lab_id!)}>
                <ExternalLink size={14} aria-hidden="true" /> {sub.locked ? "View my lab" : "Open my lab"}
              </Button>
              {state === "submitted" ? (
                <Button variant="secondary" disabled={busy} onClick={() => void run(() => unsubmitAssignment(assignment.id))}>
                  <Undo2 size={14} aria-hidden="true" /> Unsubmit
                </Button>
              ) : (
                <Button disabled={busy} onClick={() => void turnIn()}>
                  <Send size={14} aria-hidden="true" /> {state === "returned" ? "Turn in again" : "Turn in"}
                </Button>
              )}
            </>
          )}
        </div>
      )}
      {error && <p role="alert" className="mt-2 text-xs text-danger">{error}</p>}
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
    <div className="mt-4 space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <h3 className="flex flex-1 items-center gap-1.5 text-xs font-semibold uppercase tracking-wide text-fg-muted">
          <Gauge size={13} aria-hidden="true" /> Automatic checks
          <span className="font-normal normal-case">({assignment.checks.length}, {total} pts)</span>
        </h3>
        {assignment.checks_visible && !archived && (
          <Button size="sm" variant="secondary" disabled={busy} loading={busy} onClick={() => void run()}>
            <RefreshCw size={13} aria-hidden="true" /> Check my work
          </Button>
        )}
      </div>
      <p className="text-xs text-fg-muted">
        {assignment.checks_visible
          ? <>The checks run on your <strong>saved</strong> lab: save it in the workspace, and run{" "}
              <code className="rounded bg-overlay px-1">write memory</code> on routers and switches first.
              They run again when you turn it in.</>
          : "Your instructor's checks run on your saved lab when you turn it in. You'll see the results when your work is returned."}
      </p>
      {submission.checked_at ? (
        <CheckResults assignment={assignment} submission={submission} />
      ) : assignment.checks_visible && (
        <ul className="space-y-1 text-sm text-fg">
          {assignment.checks.map((c) => (
            <li key={c.id} className="flex gap-2"><span className="text-fg-subtle">•</span>
              <span className="flex-1">{c.label}</span>
              <span className="text-xs tabular-nums text-fg-muted">{c.points} pts</span></li>
          ))}
        </ul>
      )}
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </div>
  );
}

// ── Instructor ───────────────────────────────────────────────────────────────

type Filter = "all" | "review" | "returned" | "waiting";

const FILTERS: { value: Filter; label: string; match: (s: SubmissionState) => boolean }[] = [
  { value: "all", label: "All", match: () => true },
  { value: "review", label: "To review", match: (s) => s === "submitted" },
  { value: "returned", label: "Returned", match: (s) => s === "returned" },
  { value: "waiting", label: "Not turned in", match: (s) => s === "not_started" || s === "in_progress" || s === "missing" },
];

function Submissions({ assignment, onChanged }: { assignment: Assignment; onChanged: () => void }) {
  const [rows, setRows] = useState<Submission[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState<Filter>("all");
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
  const shown = (rows ?? []).filter((r) => FILTERS.find((f) => f.value === filter)!.match(r.state));

  return (
    <section className="space-y-3 rounded-xl border border-line bg-panel p-4" aria-labelledby="subs-title">
      <div className="flex flex-wrap items-center gap-3">
        <h2 id="subs-title" className="flex-1 text-sm font-semibold text-fg">Student work</h2>
        <div role="tablist" aria-label="Filter student work" className="inline-flex rounded-lg border border-line bg-overlay p-0.5">
          {FILTERS.map((f) => (
            <button key={f.value} role="tab" aria-selected={filter === f.value} onClick={() => setFilter(f.value)}
              className={"rounded-md px-2.5 py-1 text-xs font-medium transition-colors " +
                (filter === f.value ? "bg-panel text-fg shadow-sm" : "text-fg-muted hover:text-fg")}>
              {f.label} <span className="tabular-nums text-fg-subtle">{counts[f.value] ?? 0}</span>
            </button>
          ))}
        </div>
      </div>

      {assignment.status === "draft" && (
        <p className="rounded-md bg-warn/10 px-3 py-2 text-xs text-warn">
          This is a draft. Publish it so students can start.
        </p>
      )}

      {error ? (
        <p role="alert" className="py-6 text-center text-sm text-danger">
          {error} <button className="underline" onClick={() => void load()}>Retry</button>
        </p>
      ) : rows === null ? (
        <div className="space-y-2" aria-busy="true">
          {[0, 1, 2].map((i) => <div key={i} className="h-10 animate-pulse rounded-md bg-overlay" />)}
        </div>
      ) : rows.length === 0 ? (
        <p className="py-8 text-center text-sm text-fg-muted">No students in this course yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-fg-muted">
                <th className="py-2 pr-3 font-medium">Student</th>
                <th className="py-2 pr-3 font-medium">Status</th>
                <th className="py-2 pr-3 font-medium whitespace-nowrap">Turned in</th>
                {assignment.checks.length > 0 && <th className="py-2 pr-3 text-right font-medium">Checks</th>}
                <th className="py-2 pr-3 text-right font-medium">Grade</th>
                <th className="py-2 font-medium"><span className="sr-only">Actions</span></th>
              </tr>
            </thead>
            <tbody>
              {shown.map((r) => (
                <tr key={r.student.id} className="border-b border-line last:border-0">
                  <td className="py-2.5 pr-3">
                    <div className="font-medium text-fg">{r.student.full_name || r.student.email}</div>
                    <div className="text-xs text-fg-muted">{r.student.email}</div>
                  </td>
                  <td className="py-2.5 pr-3">
                    <StateChip state={r.state} late={r.late} />
                    {r.extension_due_at && (
                      <div className="mt-0.5 flex items-center gap-1 whitespace-nowrap text-[11px] text-warn"
                        title={`Extended to ${formatDue(r.extension_due_at)}`}>
                        <CalendarClock size={11} aria-hidden="true" /> Due {formatWhen(r.extension_due_at)}
                      </div>
                    )}
                  </td>
                  <td className="py-2.5 pr-3 whitespace-nowrap text-fg-muted">{formatWhen(r.submitted_at)}</td>
                  {assignment.checks.length > 0 && (
                    <td className="py-2.5 pr-3 text-right tabular-nums">
                      {r.checked_at ? (
                        <span title={`Checked ${formatWhen(r.checked_at)}`}
                          className={r.check_score === r.check_total ? "font-medium text-ok" : "text-fg"}>
                          {r.check_score}/{r.check_total}
                        </span>
                      ) : <span className="text-fg-subtle">—</span>}
                    </td>
                  )}
                  <td className="py-2.5 pr-3 text-right tabular-nums">
                    {r.grade !== null ? <span className="font-semibold text-fg">{r.grade}<span className="font-normal text-fg-muted">/{assignment.points}</span></span> : <span className="text-fg-subtle">—</span>}
                  </td>
                  <td className="py-2.5">
                    <div className="flex justify-end gap-1.5">
                      {assignment.due_at && r.status !== "returned" && (
                        <button type="button" data-ripple onClick={() => setExtending(r)}
                          aria-label={`${r.extension_due_at ? "Change the extension for" : "Give more time to"} ${r.student.full_name || r.student.email}`}
                          className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-fg hover:bg-overlay"
                          title={r.extension_due_at ? "Change or remove this student's extension" : "Give this student more time"}>
                          <CalendarClock size={12} aria-hidden="true" /> {r.extension_due_at ? "Extended" : "Extend"}
                        </button>
                      )}
                      {r.lab_id && (
                        <a href={workspaceHref(r.lab_id)} target="_blank" rel="noreferrer"
                          className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-fg hover:bg-overlay"
                          title="Open the student's lab in the workspace (read-only)">
                          <ExternalLink size={12} aria-hidden="true" /> Lab
                        </a>
                      )}
                      {(r.status === "submitted" || r.status === "returned") && (
                        <button type="button" onClick={() => setReviewing(r)}
                          className={"inline-flex items-center gap-1 rounded-md border px-2 py-1 text-xs font-medium " +
                            (r.status === "submitted"
                              ? "border-accent bg-accent text-white hover:opacity-90"
                              : "border-line text-fg hover:bg-overlay")}>
                          {r.status === "submitted" ? <CheckCircle2 size={12} aria-hidden="true" /> : <Pencil size={12} aria-hidden="true" />}
                          {r.status === "submitted" ? "Grade" : "Regrade"}
                        </button>
                      )}
                    </div>
                  </td>
                </tr>
              ))}
              {shown.length === 0 && (
                <tr><td colSpan={assignment.checks.length > 0 ? 6 : 5} className="py-8 text-center text-sm text-fg-muted">Nothing here.</td></tr>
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
        <GradeDialog assignment={assignment} submission={reviewing} onClose={() => setReviewing(null)}
          onChecked={(updated) => {
            setRows((list) => (list ?? []).map((r) => (r.student.id === updated.student.id ? updated : r)));
            setReviewing(updated);
          }}
          onReturned={(updated) => {
            setRows((list) => (list ?? []).map((r) => (r.student.id === updated.student.id ? updated : r)));
            setReviewing(null);
            onChanged();
          }} />
      )}
    </section>
  );
}

function GradeDialog({ assignment, submission, onClose, onReturned, onChecked }: {
  assignment: Assignment;
  submission: Submission;
  onClose: () => void;
  onReturned: (s: Submission) => void;
  onChecked: (s: Submission) => void;
}) {
  // Not graded yet: start from the grade the checks suggest.
  const [grade, setGrade] = useState(
    submission.grade !== null ? String(submission.grade)
      : submission.suggested_grade !== null ? String(submission.suggested_grade) : "");
  const [checking, setChecking] = useState(false);
  const [feedback, setFeedback] = useState(submission.feedback);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const name = submission.student.full_name || submission.student.email;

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

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const value = grade.trim() === "" ? null : Number(grade);
    if (value !== null && (!Number.isInteger(value) || value < 0 || value > assignment.points)) {
      setErrors({ grade: `Enter a whole number from 0 to ${assignment.points}, or leave it empty.` });
      return;
    }
    setBusy(true);
    setErrors({});
    try {
      onReturned(await returnSubmission(assignment.id, submission.student.id, { grade: value, feedback }));
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
      setBusy(false);
    }
  }

  return (
    <DialogFrame title={`Grade ${name}`} icon={CheckCircle2} onClose={onClose} onSubmit={submit} wide
      submit={
        <button type="submit" disabled={busy}
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
          {busy ? "Returning…" : "Return to student"}
        </button>
      }>
      <div className="flex flex-wrap items-center gap-2 rounded-lg bg-overlay px-3 py-2 text-xs text-fg-muted">
        <StateChip state={submission.state} late={submission.late} />
        <span>Turned in {formatWhen(submission.submitted_at)}</span>
        {submission.lab_id && (
          <a href={workspaceHref(submission.lab_id)} target="_blank" rel="noreferrer"
            className="ml-auto inline-flex items-center gap-1 font-medium text-accent hover:underline">
            <ExternalLink size={12} aria-hidden="true" /> Open their lab
          </a>
        )}
      </div>
      {assignment.checks.length > 0 && (
        <div className="space-y-2">
          <div className="flex items-center gap-2">
            <span className={LABEL + " flex-1"}>Automatic checks</span>
            <button type="button" onClick={() => void recheck()} disabled={checking}
              className="inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 text-xs text-fg hover:bg-overlay disabled:opacity-60">
              <RefreshCw size={12} className={checking ? "animate-spin" : ""} aria-hidden="true" />
              {checking ? "Checking…" : submission.checked_at ? "Run again" : "Run checks"}
            </button>
          </div>
          {submission.checked_at
            ? <CheckResults assignment={assignment} submission={submission} devices={assignment.starter_devices} />
            : <p className="text-xs text-fg-muted">The checks haven&apos;t run on this lab yet.</p>}
        </div>
      )}
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Grade (out of {assignment.points})</span>
        <div className="flex items-center gap-2">
          <input type="number" min={0} max={assignment.points} value={grade} autoFocus
            onChange={(e) => { setGrade(e.target.value); setErrors({}); }} className={FIELD + " w-28 text-lg font-semibold tabular-nums"}
            aria-invalid={errors.grade ? true : undefined} />
          <span className="text-sm text-fg-muted">/ {assignment.points}</span>
          {submission.suggested_grade !== null && (
            <button type="button" onClick={() => setGrade(String(submission.suggested_grade))}
              className="ml-auto text-xs text-accent hover:underline"
              title="The checks' points scaled to the assignment's points">
              Checks suggest {submission.suggested_grade}
            </button>
          )}
        </div>
        {errors.grade && <span role="alert" className="text-[11px] text-danger">{errors.grade}</span>}
      </label>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Feedback <span className="font-normal normal-case">(optional)</span></span>
        <textarea value={feedback} onChange={(e) => setFeedback(e.target.value)} rows={5} maxLength={5000}
          placeholder="What went well, what to fix. The student sees this with the grade."
          className={FIELD + " resize-y"} />
      </label>
      <p className="text-[11px] text-fg-muted">
        Returning hands the lab back: {name} sees the grade and feedback and can keep working and turn it in again.
      </p>
      {errors.form && <p role="alert" className="text-xs text-danger">{errors.form}</p>}
    </DialogFrame>
  );
}
