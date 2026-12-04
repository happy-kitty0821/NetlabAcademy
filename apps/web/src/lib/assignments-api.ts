/**
 * Assignments client for /api/v1/courses/…/assignments/.
 *
 * A course's instructor sets assignments; each student starts one to get
 * their own copy of the starter lab, turns it in (which locks the lab) and
 * gets it back with a grade and feedback.
 */

import { apiFetch } from "./api";
import type { CoursePerson } from "./courses-api";

export type AssignmentStatus = "draft" | "published";
export type SubmissionStatus = "in_progress" | "submitted" | "returned";
/** Where a student stands: adds "not_started", and "missing" when overdue and not turned in. */
export type SubmissionState = "not_started" | "missing" | SubmissionStatus;

// ── Automatic checks ─────────────────────────────────────────────────────────

export type CheckKind = "ping" | "show" | "config" | "address";

/**
 * One automatic check.  The course's managers get every field; students
 * only get ``id``, ``label`` (filled in from the check when it has none)
 * and ``points``.
 */
export interface AssignmentCheck {
  id: string;
  kind?: CheckKind;
  /** Device id in the starting lab. */
  device?: string;
  points: number;
  label: string;
  /** ping: reach | fail; show: contains | absent; config: present | absent. */
  expect?: string;
  target?: string;
  command?: string;
  text?: string;
  line?: string;
  address?: string;
  gateway?: string;
}

export interface CheckResult {
  id: string;
  passed: boolean;
  earned: number;
  detail: string;
}

export interface StarterDevice {
  id: string;
  hostname: string;
  model: "host" | "switch" | "router";
}

/** What the check looks for, in words (as the server describes it). */
export function describeCheck(check: AssignmentCheck, devices: StarterDevice[]): string {
  const name = devices.find((d) => d.id === check.device)?.hostname ?? check.device ?? "?";
  switch (check.kind) {
    case "ping":
      return `${name} ${check.expect === "fail" ? "can't ping" : "can ping"} ${check.target}`;
    case "show":
      return `“${check.command}” on ${name} ${check.expect === "absent" ? "doesn't show" : "shows"} “${check.text}”`;
    case "config":
      return `${name}'s configuration ${check.expect === "absent" ? "doesn't have" : "has"} “${check.line}”`;
    case "address":
      return `${name} has address ${check.address}${check.gateway ? ` and gateway ${check.gateway}` : ""}`;
    default:
      return check.label;
  }
}

/** The label students see: the instructor's, or the description. */
export function checkLabel(check: AssignmentCheck, devices: StarterDevice[]): string {
  return check.label || describeCheck(check, devices);
}

export interface Submission {
  /** null for a student who hasn't started (in the instructor's list). */
  id: string | null;
  student: CoursePerson;
  status: SubmissionStatus | "not_started";
  state: SubmissionState;
  lab_id: string | null;
  lab_name: string | null;
  /** Turned in: the lab can't change until it's unsubmitted or returned. */
  locked: boolean;
  late: boolean;
  started_at: string | null;
  submitted_at: string | null;
  /** Students only see these once the work has been returned. */
  grade: number | null;
  feedback: string;
  returned_at: string | null;
  /**
   * The last run of the automatic checks on the saved lab.  Students see
   * these when the instructor lets them check their work, or once returned.
   */
  check_results: CheckResult[];
  check_score: number | null;
  check_total: number | null;
  /** Set when the lab couldn't be started for the checks. */
  check_error: string;
  checked_at: string | null;
  /** Managers only: the checks' score scaled to the assignment's points. */
  suggested_grade: number | null;
  /** This student's due date: an extension's if they have one. */
  due_at: string | null;
  /** Set when an extension moved this student's due date. */
  extension_due_at: string | null;
}

export interface AssignmentCounts {
  students: number;
  started: number;
  turned_in: number;
  returned: number;
}

export interface Assignment {
  id: string;
  course_id: string;
  course_name: string;
  title: string;
  instructions: string;
  starter_lab: { id: string; name: string } | null;
  starter_device_count: number;
  due_at: string | null;
  points: number;
  checks: AssignmentCheck[];
  /** Students may run the checks before turning in ("Check my work"). */
  checks_visible: boolean;
  /** The starting lab's devices, which checks name (managers only). */
  starter_devices: StarterDevice[];
  status: AssignmentStatus;
  published_at: string | null;
  /** The course's managers only. */
  counts: AssignmentCounts | null;
  /** Students only: their own work, or null before they start. */
  my_submission: Submission | null;
  /** Students only: their own due date (an extension's, if they have one). */
  my_due_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface AssignmentInput {
  title: string;
  instructions?: string;
  /** null: students start from an empty canvas. */
  starter_lab_id?: string | null;
  due_at?: string | null;
  points?: number;
  checks?: Omit<AssignmentCheck, "id">[] | AssignmentCheck[];
  checks_visible?: boolean;
  status?: AssignmentStatus;
}

export function listAssignments(courseId: string): Promise<Assignment[]> {
  return apiFetch<Assignment[]>(`/courses/${courseId}/assignments/`);
}

export function getAssignment(id: string): Promise<Assignment> {
  return apiFetch<Assignment>(`/courses/assignments/${id}/`);
}

export function createAssignment(courseId: string, data: AssignmentInput): Promise<Assignment> {
  return apiFetch<Assignment>(`/courses/${courseId}/assignments/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateAssignment(id: string, changes: Partial<AssignmentInput>): Promise<Assignment> {
  return apiFetch<Assignment>(`/courses/assignments/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(changes),
  });
}

export function deleteAssignment(id: string): Promise<void> {
  return apiFetch<void>(`/courses/assignments/${id}/`, { method: "DELETE" });
}

/** Get (or create) the student's own lab for the assignment. */
export function startAssignment(id: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/start/`, { method: "POST" });
}

export function submitAssignment(id: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/submit/`, { method: "POST" });
}

export function unsubmitAssignment(id: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/unsubmit/`, { method: "POST" });
}

/** Run the checks on the student's saved lab ("Check my work"). */
export function checkMyWork(id: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/check/`, { method: "POST" });
}

/** The instructor runs the checks again on a student's saved lab. */
export function rerunChecks(id: string, studentId: string): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/submissions/${studentId}/check/`, {
    method: "POST",
  });
}

export function listSubmissions(id: string): Promise<Submission[]> {
  return apiFetch<Submission[]>(`/courses/assignments/${id}/submissions/`);
}

export function returnSubmission(
  id: string,
  studentId: string,
  data: { grade: number | null; feedback: string },
): Promise<Submission> {
  return apiFetch<Submission>(`/courses/assignments/${id}/submissions/${studentId}/return/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

/** Copy an assignment, as a draft, to this course or another one the caller teaches. */
export function duplicateAssignment(
  id: string,
  data: { course_id?: string; title?: string } = {},
): Promise<Assignment> {
  return apiFetch<Assignment>(`/courses/assignments/${id}/duplicate/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

/** What an extension change returns: the student's row, or its due-date part before they start. */
export type ExtensionResult = Pick<Submission, "state" | "due_at" | "extension_due_at"> & Partial<Submission>;

export function setExtension(id: string, studentId: string, dueAt: string): Promise<ExtensionResult> {
  return apiFetch<ExtensionResult>(`/courses/assignments/${id}/submissions/${studentId}/extension/`, {
    method: "PUT",
    body: JSON.stringify({ due_at: dueAt }),
  });
}

export function removeExtension(id: string, studentId: string): Promise<ExtensionResult> {
  return apiFetch<ExtensionResult>(`/courses/assignments/${id}/submissions/${studentId}/extension/`, {
    method: "DELETE",
  });
}

/** When the signed-in user's work is due: their extension's date for a student. */
export function dueFor(assignment: Assignment): string | null {
  return assignment.my_due_at ?? assignment.due_at;
}

export function workspaceHref(labId: string): string {
  return `/labs/workspace?lab=${labId}`;
}

export function assignmentHref(courseId: string, assignmentId: string): string {
  return `/courses/${courseId}/assignments/${assignmentId}`;
}

/** "Due Fri, Dec 12, 5:00 PM" style, or "No due date". */
export function formatDue(iso: string | null): string {
  if (!iso) return "No due date";
  return new Date(iso).toLocaleString(undefined, {
    weekday: "short", month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
}

export function formatWhen(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleString(undefined, {
    month: "short", day: "numeric", hour: "numeric", minute: "2-digit",
  });
}

/** "in 3 days", "2 hours ago": how far the due date is from now. */
export function dueRelative(iso: string | null, now = Date.now()): string | null {
  if (!iso) return null;
  const diff = new Date(iso).getTime() - now;
  const abs = Math.abs(diff);
  const units: [number, Intl.RelativeTimeFormatUnit][] = [
    [86_400_000, "day"], [3_600_000, "hour"], [60_000, "minute"],
  ];
  const fmt = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
  for (const [ms, unit] of units) {
    if (abs >= ms || unit === "minute") return fmt.format(Math.round(diff / ms), unit);
  }
  return null;
}

/** ISO → value for <input type="datetime-local"> in local time. */
export function toLocalInput(iso: string | null): string {
  if (!iso) return "";
  const d = new Date(iso);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** <input type="datetime-local"> value → ISO (or null when empty). */
export function fromLocalInput(value: string): string | null {
  return value ? new Date(value).toISOString() : null;
}

export const STATE_LABEL: Record<SubmissionState, string> = {
  not_started: "Not started",
  in_progress: "In progress",
  submitted: "Turned in",
  returned: "Returned",
  missing: "Missing",
};

/** Tailwind classes for a state chip. */
export const STATE_TONE: Record<SubmissionState, string> = {
  not_started: "border-line bg-overlay text-fg-muted",
  in_progress: "border-accent/25 bg-accent-subtle text-accent",
  submitted: "border-ok/25 bg-ok/10 text-ok",
  returned: "border-violet-200 bg-violet-50 text-violet-700",
  missing: "border-danger/25 bg-danger/10 text-danger",
};

/**
 * The student's state for an assignment, worked out in the browser so it
 * stays right as time passes (e.g. turns "missing" after the due date).
 */
export function submissionStateOf(assignment: Assignment, now = Date.now()): SubmissionState {
  const sub = assignment.my_submission;
  if (sub && sub.status !== "in_progress") return sub.status as SubmissionState;
  const due = dueFor(assignment);
  if (due && new Date(due).getTime() < now) return "missing";
  return sub ? "in_progress" : "not_started";
}
