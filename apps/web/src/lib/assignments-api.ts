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
  status: AssignmentStatus;
  published_at: string | null;
  /** The course's managers only. */
  counts: AssignmentCounts | null;
  /** Students only: their own work, or null before they start. */
  my_submission: Submission | null;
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
  if (assignment.due_at && new Date(assignment.due_at).getTime() < now) return "missing";
  return sub ? "in_progress" : "not_started";
}
