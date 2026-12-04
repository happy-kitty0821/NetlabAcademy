"use client";

/**
 * Enrol the selected students in a course, or move them from one course to
 * another (admins).  Only active student accounts are enrolled; the API
 * reports everyone else as skipped.
 */

import { useState } from "react";
import { ArrowRight, BookOpen, Shuffle } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { bulkEnrol, courseLabel, type BulkEnrolResult, type Course } from "@/lib/courses-api";
import { errorText, fieldErrors } from "@/lib/users-api";
import type { AdminUser } from "@/types/api";

export type BulkEnrolMode = "enrol" | "move";

export function BulkEnrolDialog({ mode, students, courses, defaultFrom, onClose, onDone }: {
  mode: BulkEnrolMode;
  /** The selection; non-students and inactive accounts are skipped by the API. */
  students: AdminUser[];
  courses: Course[];
  /** For "move": the course the list is filtered to, if any. */
  defaultFrom?: string;
  onClose: () => void;
  onDone: (result: BulkEnrolResult) => void;
}) {
  const moving = mode === "move";
  const active = courses.filter((c) => c.status === "active");
  const [from, setFrom] = useState(moving ? defaultFrom ?? "" : "");
  const [to, setTo] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  const eligible = students.filter((s) => s.role === "student" && s.status === "active");
  const notEligible = students.length - eligible.length;
  // How many of the selected students are in the "from" course (when known).
  const inFrom = from ? eligible.filter((s) => s.courses.some((c) => c.id === from)).length : 0;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const missing: Record<string, string> = {};
    if (moving && !from) missing.from_course_id = "Pick the course to move them out of.";
    if (!to) missing.course_id = moving ? "Pick the course to move them to." : "Pick a course.";
    if (moving && from && from === to) missing.course_id = "Pick a different course.";
    if (Object.keys(missing).length) { setErrors(missing); return; }
    setBusy(true);
    setErrors({});
    try {
      onDone(await bulkEnrol(students.map((s) => s.id), to, moving ? from : null));
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
      setBusy(false);
    }
  }

  const select = (id: string, value: string, onChange: (v: string) => void, list: Course[], error?: string) => (
    <>
      <select id={id} value={value} onChange={(e) => { onChange(e.target.value); setErrors({}); }}
        aria-invalid={!!error} className={FIELD}>
        <option value="">Choose a course…</option>
        {list.map((c) => (
          <option key={c.id} value={c.id}>
            {courseLabel(c)}{c.status === "archived" ? " (archived)" : ""} — {c.student_count} students
          </option>
        ))}
      </select>
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </>
  );

  return (
    <DialogFrame wide title={moving ? "Move students to another course" : "Enrol students in a course"}
      icon={moving ? Shuffle : BookOpen} onClose={onClose} onSubmit={submit}
      submit={
        <button type="submit" disabled={busy || eligible.length === 0}
          className="rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-[var(--text-inverse)] hover:bg-accent-strong disabled:opacity-50">
          {busy ? "Saving…" : moving ? `Move ${eligible.length}` : `Enrol ${eligible.length}`}
        </button>
      }>
      <p className="text-xs text-fg-muted">
        {eligible.length} active {eligible.length === 1 ? "student" : "students"} selected
        {notEligible > 0 && (
          <> · <span className="text-warn">{notEligible} will be skipped (not an active student account)</span></>
        )}
      </p>

      {moving ? (
        <div className="grid grid-cols-[1fr_auto_1fr] items-start gap-2">
          <div className="flex min-w-0 flex-col gap-1">
            <label htmlFor="bulk-from" className={LABEL}>From</label>
            {select("bulk-from", from, setFrom, courses, errors.from_course_id)}
          </div>
          <ArrowRight size={14} className="mt-7 text-fg-subtle" aria-hidden="true" />
          <div className="flex min-w-0 flex-col gap-1">
            <label htmlFor="bulk-to" className={LABEL}>To</label>
            {select("bulk-to", to, setTo, active.filter((c) => c.id !== from), errors.course_id)}
          </div>
        </div>
      ) : (
        <div className="flex flex-col gap-1">
          <label htmlFor="bulk-to" className={LABEL}>Course</label>
          {select("bulk-to", to, setTo, active, errors.course_id)}
        </div>
      )}

      {moving && from && (
        <p className="text-xs text-fg-muted">
          {inFrom === eligible.length
            ? "They'll be removed from the first course and added to the second."
            : `${inFrom} of them ${inFrom === 1 ? "is" : "are"} in that course; the rest are just added to the new one.`}
          {" "}Their labs and work so far stay theirs.
        </p>
      )}
      {errors.form && <p role="alert" className="text-xs text-danger">{errors.form}</p>}
      {errors.student_ids && <p role="alert" className="text-xs text-danger">{errors.student_ids}</p>}
    </DialogFrame>
  );
}
