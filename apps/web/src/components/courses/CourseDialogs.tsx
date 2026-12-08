"use client";

/**
 * Course dialogs: create or edit a course, and join one with its code.
 * Enter submits, Escape or a click outside cancels.
 */

import { useEffect, useRef, useState } from "react";
import { BookOpen, KeyRound, Pencil, X } from "lucide-react";
import {
  createCourse,
  joinCourse,
  updateCourse,
  type Course,
  type CourseInput,
} from "@/lib/courses-api";
import { errorText, fieldErrors } from "@/lib/users-api";
import type { AdminUser } from "@/types/api";

export const FIELD =
  "w-full rounded-md border border-line bg-panel px-2.5 py-1.5 text-[13px] text-fg outline-none " +
  "focus:border-accent aria-[invalid=true]:border-danger";
export const LABEL = "text-[11px] font-semibold uppercase tracking-wide text-fg-muted";

export function DialogFrame({ title, icon: Icon, onClose, onSubmit, children, submit, wide }: {
  title: string; icon: React.ElementType; onClose: () => void;
  onSubmit: (e: React.FormEvent) => void; children: React.ReactNode;
  /** true: a wider dialog; "xl": wider still (editors). */
  submit: React.ReactNode; wide?: boolean | "xl";
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div role="presentation"
      className="confirm-backdrop fixed inset-0 z-[60] flex items-center justify-center bg-fg/35 p-4"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <form role="dialog" aria-modal="true" aria-labelledby="course-dialog-title" onSubmit={onSubmit} noValidate
        className={"confirm-panel flex w-full flex-col gap-3 rounded-xl border border-line bg-panel p-4.5 shadow-xl " +
          (wide === "xl" ? "max-h-[92vh] max-w-2xl overflow-y-auto" : wide ? "max-w-lg" : "max-w-sm")}>
        <div className="flex items-center gap-2">
          <Icon size={15} className="text-accent" aria-hidden="true" />
          <h2 id="course-dialog-title" className="flex-1 text-sm font-bold text-fg">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Close"
            className="rounded p-1 text-fg-muted hover:bg-overlay">
            <X size={14} />
          </button>
        </div>
        {children}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose}
            className="rounded-md border border-line bg-surface px-3 py-1.5 text-xs text-fg hover:bg-overlay">
            Cancel
          </button>
          {submit}
        </div>
      </form>
    </div>
  );
}

function SubmitButton({ busy, disabled, children }: { busy: boolean; disabled?: boolean; children: React.ReactNode }) {
  return (
    <button type="submit" disabled={busy || disabled}
      className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
      {busy ? "Saving…" : children}
    </button>
  );
}

/**
 * Create a course, or edit one.  Pass ``teachers`` (administrators only) to
 * choose who teaches it; otherwise the signed-in user does.
 */
export function CourseFormDialog({ course, teachers, onSaved, onClose }: {
  course?: Course;
  teachers?: AdminUser[] | null;
  onSaved: (course: Course) => void;
  onClose: () => void;
}) {
  const editing = Boolean(course);
  const [form, setForm] = useState({
    name: course?.name ?? "",
    code: course?.code ?? "",
    description: course?.description ?? "",
    instructor_id: course?.instructor.id ?? "",
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const nameRef = useRef<HTMLInputElement>(null);
  useEffect(() => { nameRef.current?.focus(); }, []);

  const set = (field: keyof typeof form) =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) =>
      setForm((f) => ({ ...f, [field]: e.target.value }));

  const needsTeacher = Boolean(teachers) && !form.instructor_id;

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!form.name.trim()) { setErrors({ name: "Give the course a name." }); return; }
    if (needsTeacher) { setErrors({ instructor_id: "Choose who teaches the course." }); return; }
    setBusy(true);
    setErrors({});
    setFormError(null);
    const data: CourseInput = { name: form.name, code: form.code, description: form.description };
    if (teachers && form.instructor_id) data.instructor_id = form.instructor_id;
    try {
      onSaved(course ? await updateCourse(course.id, data) : await createCourse(data));
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(fields);
      if (!Object.keys(fields).length) setFormError(errorText(err));
      setBusy(false);
    }
  }

  return (
    <DialogFrame title={editing ? "Edit course" : "New course"} icon={editing ? Pencil : BookOpen}
      onClose={onClose} onSubmit={submit} wide
      submit={<SubmitButton busy={busy}>{editing ? "Save changes" : "Create course"}</SubmitButton>}>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-[1fr_8rem]">
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Course name</span>
          <input ref={nameRef} value={form.name} onChange={set("name")} maxLength={120}
            placeholder="e.g. CCNA 1 — Introduction to Networks" className={FIELD}
            aria-invalid={errors.name ? true : undefined} />
          {errors.name && <span role="alert" className="text-[11px] text-danger">{errors.name}</span>}
        </label>
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Code <span className="font-normal normal-case">(optional)</span></span>
          <input value={form.code} onChange={set("code")} maxLength={20} placeholder="NET101"
            className={FIELD + " uppercase"} aria-invalid={errors.code ? true : undefined} />
          {errors.code && <span role="alert" className="text-[11px] text-danger">{errors.code}</span>}
        </label>
      </div>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Description <span className="font-normal normal-case">(optional)</span></span>
        <textarea value={form.description} onChange={set("description")} rows={3}
          placeholder="What students will learn, meeting times, anything they should know."
          className={FIELD + " resize-y"} />
      </label>
      {teachers && (
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Instructor</span>
          <select value={form.instructor_id} onChange={set("instructor_id")} className={FIELD}
            aria-invalid={errors.instructor_id ? true : undefined}>
            <option value="">Choose an instructor…</option>
            {teachers.map((t) => (
              <option key={t.id} value={t.id}>
                {t.full_name || t.email}{t.role === "admin" ? " (administrator)" : ""} — {t.email}
              </option>
            ))}
          </select>
          {errors.instructor_id && <span role="alert" className="text-[11px] text-danger">{errors.instructor_id}</span>}
        </label>
      )}
      {!editing && (
        <p className="text-[11px] text-fg-muted">
          A join code is created with the course. Share it with your students, or add them by email.
        </p>
      )}
      {formError && <p role="alert" className="text-xs text-danger">{formError}</p>}
    </DialogFrame>
  );
}

/** The join-code field and button, used by the dialog and the /courses/join page. */
export function JoinCourseForm({ initialCode = "", onJoined, autoFocus, footer }: {
  initialCode?: string;
  onJoined: (course: Course) => void;
  autoFocus?: boolean;
  /** Rendered next to the Join button (e.g. Cancel). */
  footer?: React.ReactNode;
}) {
  const [code, setCode] = useState(initialCode);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => { if (autoFocus) ref.current?.focus(); }, [autoFocus]);
  const cleaned = code.replace(/[^a-z0-9]/gi, "");

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    if (!cleaned || busy) return;
    setBusy(true);
    setError(null);
    try {
      onJoined(await joinCourse(cleaned));
    } catch (err) {
      setError(fieldErrors(err).code ?? errorText(err));
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3" noValidate>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Join code</span>
        <input ref={ref} value={code} onChange={(e) => setCode(e.target.value.toUpperCase())}
          maxLength={12} placeholder="ABCD-EFGH" autoComplete="off" spellCheck={false}
          aria-invalid={error ? true : undefined}
          className={FIELD + " py-2.5 text-center font-mono text-lg tracking-[0.3em] placeholder:tracking-[0.3em]"} />
        <span className="text-[11px] text-fg-muted">Your instructor gives you this 8-character code.</span>
      </label>
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
      <div className="flex justify-end gap-2">
        {footer}
        <button type="submit" disabled={!cleaned || busy}
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
          {busy ? "Joining…" : "Join course"}
        </button>
      </div>
    </form>
  );
}

export function JoinCourseDialog({ onJoined, onClose }: {
  onJoined: (course: Course) => void;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div role="presentation"
      className="confirm-backdrop fixed inset-0 z-[60] flex items-center justify-center bg-fg/35 p-4"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div role="dialog" aria-modal="true" aria-labelledby="join-dialog-title"
        className="confirm-panel flex w-full max-w-sm flex-col gap-3 rounded-xl border border-line bg-panel p-4.5 shadow-xl">
        <div className="flex items-center gap-2">
          <KeyRound size={15} className="text-accent" aria-hidden="true" />
          <h2 id="join-dialog-title" className="flex-1 text-sm font-bold text-fg">Join a course</h2>
          <button type="button" onClick={onClose} aria-label="Close"
            className="rounded p-1 text-fg-muted hover:bg-overlay">
            <X size={14} />
          </button>
        </div>
        <JoinCourseForm autoFocus onJoined={onJoined}
          footer={
            <button type="button" onClick={onClose}
              className="rounded-md border border-line bg-surface px-3 py-1.5 text-xs text-fg hover:bg-overlay">
              Cancel
            </button>
          } />
      </div>
    </div>
  );
}
