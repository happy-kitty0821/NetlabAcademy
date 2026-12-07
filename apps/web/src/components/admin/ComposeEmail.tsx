"use client";

/**
 * Write an email to users (admins).  It goes to active accounts only:
 * the people picked on the Users page, or everyone, everyone with a role,
 * or a course's students.  "Review" counts the recipients first; replies
 * go to the sender's own address.
 */

import { useState } from "react";
import { ArrowLeft, Mail, Send } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { courseLabel, type Course } from "@/lib/courses-api";
import { sendToUsers, type Audience, type SendResult } from "@/lib/mail-api";
import { errorText, fieldErrors } from "@/lib/users-api";
import type { AdminUser, Role } from "@/types/api";

type Choice = "everyone" | Role | "course";

const CHOICES: { value: Choice; label: string }[] = [
  { value: "everyone", label: "Everyone" },
  { value: "student", label: "All students" },
  { value: "instructor", label: "All instructors" },
  { value: "admin", label: "All administrators" },
  { value: "course", label: "A course's students" },
];

const MAX_MESSAGE = 10_000;

function people(n: number) {
  return `${n} ${n === 1 ? "person" : "people"}`;
}

export function ComposeEmail({ users, courses, onClose, onSent }: {
  /** Send to these people (from the Users page); otherwise pick an audience. */
  users?: AdminUser[];
  courses: Course[];
  onClose: () => void;
  onSent: (result: SendResult) => void;
}) {
  const [choice, setChoice] = useState<Choice>("everyone");
  const [courseId, setCourseId] = useState("");
  const [subject, setSubject] = useState("");
  const [message, setMessage] = useState("");
  const [review, setReview] = useState<SendResult | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  function audience(): Audience {
    if (users) return { audience: "users", user_ids: users.map((u) => u.id) };
    if (choice === "everyone") return { audience: "everyone" };
    if (choice === "course") return { audience: "course", course_id: courseId };
    return { audience: "role", role: choice };
  }

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    const missing: Record<string, string> = {};
    if (!subject.trim()) missing.subject = "Give the email a subject.";
    if (!message.trim()) missing.message = "Write a message.";
    if (!users && choice === "course" && !courseId) missing.course_id = "Choose a course.";
    if (Object.keys(missing).length) { setErrors(missing); return; }
    setBusy(true);
    setErrors({});
    try {
      if (!review) {
        setReview(await sendToUsers(subject, message, audience(), true));
      } else {
        onSent(await sendToUsers(subject, message, audience()));
        return;
      }
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
    }
    setBusy(false);
  }

  const edit = (set: (v: string) => void) =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement>) => {
      set(e.target.value);
      setReview(null);
      setErrors({});
    };

  const submitLabel = busy
    ? (review ? "Sending…" : "Counting…")
    : review ? `Send to ${people(review.recipients)}` : "Review";

  return (
    <DialogFrame wide title="Email users" icon={Mail} onClose={onClose} onSubmit={submit}
      submit={
        <button type="submit" disabled={busy || (review !== null && review.recipients === 0)}
          className="inline-flex items-center gap-1.5 rounded-md bg-accent px-3 py-1.5 text-xs font-semibold text-[var(--text-inverse)] hover:bg-accent-strong disabled:opacity-50">
          {review && <Send size={12} aria-hidden="true" />} {submitLabel}
        </button>
      }>
      <div className="-mr-2 flex max-h-[65vh] flex-col gap-3 overflow-y-auto pr-2">
        {users ? (
          <p className="text-xs text-fg-muted">
            To the {people(users.length)} you selected
            {users.length <= 3 && <>: {users.map((u) => u.email).join(", ")}</>}.
          </p>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            <label className="flex flex-col gap-1">
              <span className={LABEL}>To</span>
              <select value={choice} onChange={edit((v) => setChoice(v as Choice))} className={FIELD}>
                {CHOICES.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
              </select>
            </label>
            {choice === "course" && (
              <label className="flex flex-col gap-1">
                <span className={LABEL}>Course</span>
                <select value={courseId} onChange={edit(setCourseId)} className={FIELD}
                  aria-invalid={!!errors.course_id}>
                  <option value="">Choose a course…</option>
                  {courses.map((c) => (
                    <option key={c.id} value={c.id}>
                      {courseLabel(c)}{c.status === "archived" ? " (archived)" : ""}
                    </option>
                  ))}
                </select>
                {errors.course_id && <span role="alert" className="text-xs text-danger">{errors.course_id}</span>}
              </label>
            )}
          </div>
        )}

        <label className="flex flex-col gap-1">
          <span className={LABEL}>Subject</span>
          <input value={subject} onChange={edit(setSubject)} maxLength={200} className={FIELD}
            aria-invalid={!!errors.subject} placeholder="e.g. Lab night on Thursday" />
          {errors.subject && <span role="alert" className="text-xs text-danger">{errors.subject}</span>}
        </label>
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Message</span>
          <textarea value={message} onChange={edit(setMessage)} maxLength={MAX_MESSAGE} rows={8}
            className={FIELD + " min-h-[9rem] resize-y"} aria-invalid={!!errors.message} />
          <span className="flex justify-between gap-2 text-[11px] text-fg-muted">
            <span>Plain text. Replies go to your own address.</span>
            <span className="tabular-nums">{message.length}/{MAX_MESSAGE}</span>
          </span>
          {errors.message && <span role="alert" className="text-xs text-danger">{errors.message}</span>}
        </label>

        {review && (
          <div role="status" className={"rounded-md border px-3 py-2 text-xs " +
            (review.recipients ? "border-line bg-overlay text-fg" : "border-warn/25 bg-warn/10 text-fg")}>
            {review.recipients
              ? <>It goes to <strong>{people(review.recipients)}</strong>
                  {review.sample.length > 0 && <> ({review.sample.join(", ")}{review.recipients > review.sample.length ? ", …" : ""})</>}.</>
              : "None of them has an active account to email."}
            {review.left_out > 0 && (
              <span className="mt-1 block text-fg-muted">
                {people(review.left_out)} left out: invited, suspended or archived accounts get nothing.
              </span>
            )}
            <button type="button" onClick={() => setReview(null)}
              className="mt-1.5 flex items-center gap-1 text-accent hover:underline">
              <ArrowLeft size={11} aria-hidden="true" /> Edit
            </button>
          </div>
        )}
        {(errors.form || errors.audience || errors.user_ids) && (
          <p role="alert" className="text-xs text-danger">{errors.form || errors.audience || errors.user_ids}</p>
        )}
      </div>
    </DialogFrame>
  );
}
