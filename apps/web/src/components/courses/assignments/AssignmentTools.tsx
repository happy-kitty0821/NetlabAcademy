"use client";

/**
 * Instructor tools on an assignment page:
 *
 *   DuplicateDialog  copy the assignment, as a draft, to this or another course
 *   ExtensionDialog  give one student a later due date, or take it back
 */

import { useEffect, useState } from "react";
import { CalendarClock, CopyPlus } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import {
  duplicateAssignment, formatDue, fromLocalInput, removeExtension, setExtension, toLocalInput,
  type Assignment, type ExtensionResult, type Submission,
} from "@/lib/assignments-api";
import { courseLabel, listCourses, type Course } from "@/lib/courses-api";
import { errorText, fieldErrors } from "@/lib/users-api";

const PRIMARY =
  "rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white " +
  "disabled:cursor-not-allowed disabled:opacity-60";

// ── Duplicate ────────────────────────────────────────────────────────────────

export function DuplicateDialog({ assignment, onClose, onCopied }: {
  assignment: Assignment;
  onClose: () => void;
  onCopied: (copy: Assignment) => void;
}) {
  const [courses, setCourses] = useState<Course[] | null>(null);
  const [courseId, setCourseId] = useState(assignment.course_id);
  const [title, setTitle] = useState(`${assignment.title} (copy)`);
  const [titleTouched, setTitleTouched] = useState(false);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    listCourses("active")
      .then((list) => setCourses(list.filter((c) => c.can_manage)))
      .catch(() => setCourses([]));
  }, []);

  // In another course the copy keeps the original title, unless it was changed.
  function pickCourse(id: string) {
    setCourseId(id);
    if (!titleTouched) setTitle(id === assignment.course_id ? `${assignment.title} (copy)` : assignment.title);
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!title.trim()) {
      setErrors({ title: "Give the copy a title." });
      return;
    }
    setBusy(true);
    setErrors({});
    try {
      onCopied(await duplicateAssignment(assignment.id, { course_id: courseId, title: title.trim() }));
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
      setBusy(false);
    }
  }

  const checks = assignment.checks.length;
  return (
    <DialogFrame title="Duplicate assignment" icon={CopyPlus} onClose={onClose} onSubmit={submit}
      submit={<button type="submit" data-ripple disabled={busy || courses === null} className={PRIMARY}>
        {busy ? "Copying…" : "Make a copy"}
      </button>}>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Copy to</span>
        <select value={courseId} onChange={(e) => pickCourse(e.target.value)} disabled={courses === null}
          className={FIELD} aria-invalid={errors.course_id ? true : undefined}>
          {courses === null && <option>Loading your courses…</option>}
          {courses?.map((c) => (
            <option key={c.id} value={c.id}>
              {courseLabel(c)}{c.id === assignment.course_id ? " (this course)" : ""}
            </option>
          ))}
        </select>
        {errors.course_id && <span role="alert" className="text-[11px] text-danger">{errors.course_id}</span>}
      </label>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Title</span>
        <input value={title} maxLength={200} autoFocus
          onChange={(e) => { setTitle(e.target.value); setTitleTouched(true); setErrors({}); }}
          className={FIELD} aria-invalid={errors.title ? true : undefined} />
        {errors.title && <span role="alert" className="text-[11px] text-danger">{errors.title}</span>}
      </label>
      <ul className="space-y-0.5 rounded-lg bg-overlay px-3 py-2 text-xs text-fg-muted">
        <li>Copies the instructions, starting lab, points{assignment.due_at ? ", due date" : ""}, late work and
          resubmission settings
          {checks ? ` and ${checks} automatic ${checks === 1 ? "check" : "checks"}` : ""}.</li>
        <li>The copy is a <strong className="text-fg">draft</strong>: students see it once you publish it.</li>
        <li>Students&apos; work and grades stay with this assignment.</li>
      </ul>
      {errors.form && <p role="alert" className="text-xs text-danger">{errors.form}</p>}
    </DialogFrame>
  );
}

// ── Extension ────────────────────────────────────────────────────────────────

/** A day after ``iso``, or after now if that's later, as a datetime-local value. */
function dayAfter(iso: string): string {
  return toLocalInput(new Date(Math.max(new Date(iso).getTime(), Date.now()) + 86_400_000).toISOString());
}

export function ExtensionDialog({ assignment, row, onClose, onChanged }: {
  assignment: Assignment;
  row: Submission;
  onClose: () => void;
  onChanged: (result: ExtensionResult) => void;
}) {
  const due = assignment.due_at!;
  const current = row.extension_due_at;
  const [value, setValue] = useState(current ? toLocalInput(current) : dayAfter(due));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"save" | "remove" | null>(null);
  const name = row.student.full_name || row.student.email;

  async function run(kind: "save" | "remove") {
    const iso = fromLocalInput(value);
    if (kind === "save") {
      if (!iso) return setError("Choose the new due date and time.");
      if (new Date(iso).getTime() <= new Date(due).getTime()) {
        return setError("Pick a time after the assignment's due date.");
      }
    }
    setBusy(kind);
    setError(null);
    try {
      onChanged(kind === "save"
        ? await setExtension(assignment.id, row.student.id, iso!)
        : await removeExtension(assignment.id, row.student.id));
    } catch (err) {
      setError(fieldErrors(err).due_at ?? errorText(err));
      setBusy(null);
    }
  }

  return (
    <DialogFrame title={`Extension for ${name}`} icon={CalendarClock} onClose={onClose}
      onSubmit={(e) => { e.preventDefault(); void run("save"); }}
      submit={
        <>
          {current && (
            <button type="button" data-ripple onClick={() => void run("remove")} disabled={busy !== null}
              className="rounded-md border border-danger px-3 py-1.5 text-xs font-medium text-danger hover:bg-danger/5 disabled:opacity-60">
              {busy === "remove" ? "Removing…" : "Remove extension"}
            </button>
          )}
          <button type="submit" data-ripple disabled={busy !== null} className={PRIMARY}>
            {busy === "save" ? "Saving…" : current ? "Change date" : "Give extension"}
          </button>
        </>
      }>
      <div className="rounded-lg bg-overlay px-3 py-2 text-xs text-fg-muted">
        Everyone else&apos;s work is due <strong className="text-fg">{formatDue(due)}</strong>.
        {current && <> {name}&apos;s is now due <strong className="text-fg">{formatDue(current)}</strong>.</>}
      </div>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>New due date for {name}</span>
        <input type="datetime-local" value={value} min={toLocalInput(due)} autoFocus
          onChange={(e) => { setValue(e.target.value); setError(null); }}
          className={FIELD} aria-invalid={error ? true : undefined} />
      </label>
      <p className="text-[11px] text-fg-muted">
        Until then their work isn&apos;t missing, and turning it in isn&apos;t late
        {assignment.accept_late ? "" : ", and the assignment stays open for them"}. They get a notification.
        {row.turn_ins_left === 0 && " They have no turn-ins left: allow another one when you grade their work."}
      </p>
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </DialogFrame>
  );
}
