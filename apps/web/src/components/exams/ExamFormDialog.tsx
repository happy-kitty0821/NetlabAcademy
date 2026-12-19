"use client";

/**
 * An exam's settings.  A new exam starts as a draft: its questions are
 * chosen on its own page, and it is published from there.
 *
 * "Exam", "Cisco-style exam" and the others only fill in sensible settings,
 * which can then be changed like any others.
 */

import { useEffect, useRef, useState } from "react";
import { FileQuestion, Pencil } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { MarkdownField } from "@/components/ui/Markdown";
import { fromLocalInput, toLocalInput } from "@/lib/assignments-api";
import {
  createExam, FEEDBACK_LABEL, getBlueprints, updateExam, type Blueprint, type Exam, type ExamSettings, type Feedback,
} from "@/lib/exams-api";
import { errorText, fieldErrors } from "@/lib/users-api";

type NumberField = "time_limit" | "max_attempts" | "draw_count" | "points" | "pass_percent" | "lock_limit";
type Form = Omit<ExamSettings, NumberField> & Record<NumberField, string>;

const PRESETS: { label: string; text: string; values: Partial<Form> }[] = [
  { label: "Exam", text: "Timed, one attempt, graded",
    values: { time_limit: "60", max_attempts: "1", feedback: "submit", graded: true, one_way: false, blueprint: "" } },
  { label: "Cisco-style exam", text: "No going back, domains by weight",
    values: {
      time_limit: "120", max_attempts: "1", feedback: "score", graded: true, one_way: true, blueprint: "ccna-2.0",
      draw_count: "100", shuffle_questions: true, shuffle_options: true,
    } },
  { label: "Practice test", text: "Timed, any number of attempts",
    values: { time_limit: "60", max_attempts: "", feedback: "submit", graded: false, one_way: false, blueprint: "" } },
  { label: "Study quiz", text: "No clock, answers as they go",
    values: { time_limit: "", max_attempts: "", feedback: "each", graded: false, one_way: false, blueprint: "" } },
];

/** Errors shown under their own field; any other goes at the bottom. */
const SHOWN_AT_FIELD = new Set(["title", "opens_at", "closes_at", "time_limit", "max_attempts", "draw_count", "points", "pass_percent", "lock_limit"]);

const text = (n: number | null | undefined) => (n == null ? "" : String(n));

export function ExamFormDialog({ courseId, exam, onSaved, onClose }: {
  courseId: string;
  exam?: Exam;
  onSaved: (exam: Exam) => void;
  onClose: () => void;
}) {
  const [form, setForm] = useState<Form>({
    title: exam?.title ?? "",
    instructions: exam?.instructions ?? "",
    opens_at: toLocalInput(exam?.opens_at ?? null),
    closes_at: toLocalInput(exam?.closes_at ?? null),
    time_limit: exam ? text(exam.time_limit) : "60",
    max_attempts: exam ? text(exam.max_attempts) : "1",
    score_policy: exam?.score_policy ?? "best",
    draw_count: text(exam?.draw_count),
    blueprint: exam?.blueprint ?? "",
    one_way: exam?.one_way ?? false,
    shuffle_questions: exam?.shuffle_questions ?? true,
    shuffle_options: exam?.shuffle_options ?? true,
    partial_credit: exam?.partial_credit ?? false,
    feedback: exam?.feedback ?? "submit",
    graded: exam?.graded ?? true,
    points: text(exam?.points ?? 100),
    pass_percent: text(exam?.pass_percent),
    lock_copy: exam?.lock_copy ?? false,
    lock_tabs: exam?.lock_tabs ?? false,
    lock_limit: exam ? text(exam.lock_limit) : "3",
  });
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const titleRef = useRef<HTMLInputElement>(null);
  useEffect(() => { titleRef.current?.focus(); }, []);
  const [blueprints, setBlueprints] = useState<Blueprint[]>([]);
  useEffect(() => { getBlueprints().then(setBlueprints).catch(() => undefined); }, []);
  // Only certifications whose weights are known can set the draw.
  const weighted = blueprints.filter((b) => b.domains.every((d) => d.weight));
  const chosen = weighted.find((b) => b.id === form.blueprint);

  const patch = (changes: Partial<Form>) => setForm((f) => ({ ...f, ...changes }));
  const locked = form.lock_copy || form.lock_tabs;
  const started = Boolean(exam?.counts && exam.counts.submitted + exam.counts.in_progress > 0);

  async function save() {
    if (!form.title.trim()) { setErrors({ title: "Give the exam a title." }); titleRef.current?.focus(); return; }
    setBusy(true);
    setErrors({});
    const number = (value: string) => (value.trim() === "" ? null : Number(value));
    const data: Partial<ExamSettings> = {
      ...form,
      opens_at: fromLocalInput(form.opens_at ?? ""),
      closes_at: fromLocalInput(form.closes_at ?? ""),
      time_limit: number(form.time_limit),
      max_attempts: number(form.max_attempts),
      draw_count: number(form.draw_count),
      pass_percent: number(form.pass_percent),
      points: number(form.points) ?? 100,
      lock_limit: locked ? number(form.lock_limit) : null,
    };
    // Fixed once someone has started; sending them back unchanged is pointless.
    if (started) { delete data.draw_count; delete data.partial_credit; delete data.blueprint; delete data.one_way; }
    try {
      onSaved(exam ? await updateExam(exam.id, data) : await createExam(courseId, data));
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
      setBusy(false);
    }
  }

  const numberField = (name: NumberField,
    label: string, placeholder: string, max: number, disabled = false) => (
    <label className="flex flex-col gap-1">
      <span className={LABEL}>{label}</span>
      <input type="number" min={1} max={max} value={form[name]} placeholder={placeholder} disabled={disabled}
        onChange={(e) => patch({ [name]: e.target.value })} className={FIELD + " disabled:bg-overlay disabled:text-fg-muted"}
        aria-invalid={errors[name] ? true : undefined} />
      {errors[name] && <span role="alert" className="text-[11px] text-danger">{errors[name]}</span>}
    </label>
  );
  const check = (name: "shuffle_questions" | "shuffle_options" | "partial_credit" | "graded" | "one_way" | "lock_copy" | "lock_tabs", label: string, disabled = false) => (
    <label className={"flex items-start gap-2 text-xs " + (disabled ? "text-fg-subtle" : "text-fg")}>
      <input type="checkbox" className="mt-0.5" checked={form[name]} disabled={disabled}
        onChange={(e) => patch({ [name]: e.target.checked })} />
      {label}
    </label>
  );

  return (
    <DialogFrame title={exam ? "Exam settings" : "New exam"} icon={exam ? Pencil : FileQuestion} wide="xl" onClose={onClose}
      onSubmit={(e) => { e.preventDefault(); void save(); }}
      submit={
        <button type="submit" disabled={busy} data-ripple
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60">
          {busy ? "Saving…" : exam ? "Save changes" : "Create and add questions"}
        </button>
      }>
      {!exam && (
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {PRESETS.map((p) => {
            const on = Object.entries(p.values).every(([k, v]) => form[k as keyof Form] === v);
            return (
              <button key={p.label} type="button" aria-pressed={on} data-ripple
                // 100 questions belong to the Cisco preset, not to the one chosen after it.
                onClick={() => patch(form.one_way && !p.values.one_way ? { draw_count: "", ...p.values } : p.values)}
                className={"rounded-lg border px-3 py-2 text-left transition-colors " +
                  (on ? "border-accent bg-accent-subtle/50" : "border-line hover:bg-overlay")}>
                <span className="block text-xs font-semibold text-fg">{p.label}</span>
                <span className="block text-[11px] text-fg-muted">{p.text}</span>
              </button>
            );
          })}
        </div>
      )}

      <label className="flex flex-col gap-1">
        <span className={LABEL}>Title</span>
        <input ref={titleRef} value={form.title} onChange={(e) => patch({ title: e.target.value })} maxLength={200}
          placeholder="e.g. Midterm: switching and routing" className={FIELD} aria-invalid={errors.title ? true : undefined} />
        {errors.title && <span role="alert" className="text-[11px] text-danger">{errors.title}</span>}
      </label>
      <MarkdownField label={<>Instructions <span className="font-normal normal-case">(optional)</span></>} rows={3}
        value={form.instructions} onChange={(instructions) => patch({ instructions })}
        placeholder="What it covers and what students may use" />

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        {(["opens_at", "closes_at"] as const).map((name) => (
          <label key={name} className="flex flex-col gap-1">
            <span className={LABEL}>{name === "opens_at" ? "Opens" : "Closes"} <span className="font-normal normal-case">(optional)</span></span>
            <input type="datetime-local" value={form[name] ?? ""} onChange={(e) => patch({ [name]: e.target.value })}
              className={FIELD} aria-invalid={errors[name] ? true : undefined} />
            {errors[name] && <span role="alert" className="text-[11px] text-danger">{errors[name]}</span>}
          </label>
        ))}
        {numberField("time_limit", "Time limit (minutes)", "No limit", 600)}
        {numberField("max_attempts", "Attempts", "As many as they like", 100)}
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Show correct answers</span>
          <select value={form.feedback} onChange={(e) => patch({ feedback: e.target.value as Feedback })} className={FIELD}>
            {Object.entries(FEEDBACK_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Score that counts</span>
          <select value={form.score_policy} className={FIELD}
            onChange={(e) => patch({ score_policy: e.target.value as ExamSettings["score_policy"] })}>
            <option value="best">Best attempt</option>
            <option value="latest">Latest attempt</option>
          </select>
        </label>
        {numberField("draw_count", "Questions per student", "All of them", 300, started)}
        {numberField("pass_percent", "Pass mark (%)", "None", 100)}
        <label className="flex flex-col gap-1 sm:col-span-2">
          <span className={LABEL}>Mix of questions</span>
          <select value={form.blueprint} disabled={started} onChange={(e) => patch({ blueprint: e.target.value })}
            className={FIELD + " disabled:bg-overlay disabled:text-fg-muted"} aria-invalid={errors.blueprint ? true : undefined}>
            <option value="">As in the exam&apos;s own questions</option>
            {weighted.map((b) => <option key={b.id} value={b.id}>By the domain weights of {b.name}</option>)}
            {form.blueprint && !chosen && <option value={form.blueprint}>{form.blueprint}</option>}
          </select>
        </label>
      </div>
      <p className="-mt-1 text-[11px] text-fg-muted">
        {chosen
          ? `Each student gets ${chosen.domains.map((d) => `${d.weight}% ${d.name}`).join(", ")}, and their score for each domain. The exam needs enough questions tagged with every domain.`
          : "With fewer questions per student than the exam has, each student gets a random draw with the same mix of topics."}
        {form.feedback === "submit" && " Students who finish early could pass the answers on; “When the exam closes” avoids that."}
      </p>

      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {check("shuffle_questions", "Shuffle the questions")}
        {check("shuffle_options", "Shuffle the options")}
        {check("one_way", "One question at a time, without going back", started)}
        {check("partial_credit", "Partial credit for partly right answers: a wrong choice cancels a right one", started)}
        {check("graded", "Count it in the gradebook")}
      </div>
      {form.graded && <div className="sm:w-1/2 sm:pr-1.5">{numberField("points", "Points in the gradebook", "100", 1000)}</div>}

      <fieldset className="space-y-2.5 rounded-lg border border-line p-3">
        <legend className={LABEL + " px-1"}>Exam lock</legend>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
          {check("lock_copy", "Block copying the questions and pasting text from elsewhere")}
          {check("lock_tabs", "Warn students who leave for another tab, window or page")}
        </div>
        {locked && (
          <div className="sm:w-1/2 sm:pr-1.5">{numberField("lock_limit", "Submit the exam at this many warnings", "Never, only warn", 20)}</div>
        )}
        <p className="text-[11px] text-fg-muted">
          {locked
            ? "Each blocked copy or paste and each time away is one warning. You see them in the results. A browser can't stop someone from using a phone or another computer, so treat warnings as a reason to ask, not as proof."
            : "Off: you still see how often each student left the page."}
        </p>
      </fieldset>

      {started && (
        <p className="text-[11px] text-fg-muted">
          Students have started, so the number and mix of questions, going back and partial credit are fixed. More time also reaches those
          taking it now; less time doesn&apos;t.
        </p>
      )}
      {Object.entries(errors).filter(([name]) => !SHOWN_AT_FIELD.has(name)).map(([name, message]) => (
        <p key={name} role="alert" className="text-xs text-danger">{message}</p>
      ))}
    </DialogFrame>
  );
}
