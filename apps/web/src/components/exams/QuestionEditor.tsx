"use client";

/**
 * Write a question, or change one.  Changing what it asks saves a new
 * version: exams that already use the question keep the one they have.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Eye, FileQuestion, Pencil, Plus, Trash2 } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { MarkdownField } from "@/components/ui/Markdown";
import {
  asStudent, captureHref, createQuestion, DIFFICULTY_LABEL, KIND_LABEL, updateQuestion,
  type AnswerOption, type Blueprint, type Question, type QuestionInput, type QuestionKind,
} from "@/lib/exams-api";
import { errorText, fieldErrors } from "@/lib/users-api";
import { DiagramField } from "./Diagram";
import { LabAnswer } from "./LabAnswer";
import { AnswerRows, asKind, IconButton, withoutEmptyRows } from "./QuestionAnswers";
import { LabCard } from "./LabCard";
import { CaptureField } from "./PacketCapture";
import { QuestionView } from "./QuestionView";

const MAX_OPTIONS = 10;
const blank = (): AnswerOption => ({ text: "", correct: false });

function initial(question?: Question): QuestionInput {
  if (question) {
    const { kind, prompt, exhibit, diagram, capture, options, targets, subnet, ai_request, lab, checks, explanation, shuffle, track, domain, topic, difficulty, status, shared } = question;
    return { kind, prompt, exhibit, diagram, capture, options, targets, subnet, ai_request, lab, checks, explanation, shuffle, track, domain, topic, difficulty, status, shared };
  }
  return {
    kind: "single", prompt: "", exhibit: "", diagram: null, capture: null, ai_request: "", options: [blank(), blank(), blank(), blank()], targets: [],
    subnet: null, lab: null, checks: [], explanation: "",
    shuffle: true, track: "ccna-2.0", domain: "", topic: "", difficulty: "medium", status: "draft", shared: false,
  };
}

export function QuestionEditor({ question, blueprints, topics, onSaved, onClose }: {
  question?: Question;
  blueprints: Blueprint[];
  topics: string[];
  onSaved: (question: Question) => void;
  onClose: () => void;
}) {
  const confirm = useConfirm();
  const start = useRef(initial(question));
  const [form, setForm] = useState(start.current);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [preview, setPreview] = useState(false);
  const errorRef = useRef<HTMLParagraphElement>(null);

  useEffect(() => { if (Object.keys(errors).length) errorRef.current?.scrollIntoView({ block: "nearest" }); }, [errors]);

  const patch = useCallback((changes: Partial<QuestionInput>) => setForm((f) => ({ ...f, ...changes })), []);
  // While a dialog of the checks is open, Escape closes that one, not this.
  const inner = useRef(false);
  const onDialog = useCallback((open: boolean) => {
    if (open) inner.current = true;
    else setTimeout(() => { inner.current = false; });      // after every handler of this key press
  }, []);
  const options = form.options;
  const domains = blueprints.find((b) => b.id === form.track)?.domains ?? [];

  function setKind(kind: QuestionKind) {
    if (kind === form.kind) return;
    patch(asKind(form, kind));
    setErrors({});
  }

  function setOption(index: number, changes: Partial<AnswerOption>) {
    patch({
      options: options.map((o, i) => {
        if (i === index) return { ...o, ...changes };
        // One right answer: marking another moves the mark.
        return changes.correct && form.kind !== "multiple" ? { ...o, correct: false } : o;
      }),
    });
  }

  function move(index: number, by: number) {
    const next = [...options];
    [next[index], next[index + by]] = [next[index + by], next[index]];
    patch({ options: next });
  }

  async function close() {
    if (inner.current) return;
    if (JSON.stringify(form) !== JSON.stringify(start.current)) {
      const ok = await confirm({
        title: "Discard your changes?",
        message: "This question hasn't been saved.",
        confirmLabel: "Discard",
        cancelLabel: "Keep editing",
        tone: "warning",
        from: { label: "Question", icon: FileQuestion },
        to: { label: "Discarded", icon: Trash2 },
      });
      if (!ok) return;
    }
    onClose();
  }

  async function save(status: QuestionInput["status"]) {
    setBusy(true);
    setErrors({});
    // Empty rows at the end are just unused space in the form.
    const data = { ...withoutEmptyRows(form), capture_id: form.capture?.id ?? null, status };
    // In review, the status isn't the form's to change: the reviewer may have decided by now.
    const change = status === "review" ? { ...data, status: undefined } : data;
    try {
      onSaved(question ? await updateQuestion(question.id, change) : await createQuestion(data));
    } catch (err) {
      const fields = fieldErrors(err);
      if (fields.options?.includes("[object")) fields.options = "Every option marked as correct needs text.";
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
      setBusy(false);
    }
  }

  const shown = useMemo(() => asStudent(withoutEmptyRows(form)), [form]);
  const choices = form.kind === "single" || form.kind === "multiple" || form.kind === "true_false";
  const button = "rounded-md border px-3 py-1.5 text-xs font-semibold disabled:cursor-not-allowed disabled:opacity-60";
  const published = form.status === "published";

  return (
    <DialogFrame title={question ? "Edit question" : "New question"} icon={question ? Pencil : FileQuestion}
      wide="xl" onClose={() => void close()}
      onSubmit={(e) => { e.preventDefault(); void save(form.status); }}
      submit={
        <>
          <button type="submit" disabled={busy} data-ripple
            className={button + (published ? " border-accent bg-accent text-white" : " border-line bg-surface text-fg hover:bg-overlay")}>
            {busy ? "Saving…" : question ? "Save" : "Save as draft"}
          </button>
          {!published && (
            <button type="button" disabled={busy} data-ripple onClick={() => void save("published")}
              className={button + " border-accent bg-accent text-white"}>
              Save and publish
            </button>
          )}
        </>
      }>
      <div role="radiogroup" aria-label="Type of question" className="grid grid-cols-1 gap-1 rounded-lg bg-overlay p-1 min-[26rem]:grid-cols-2 sm:grid-cols-3">
        {(Object.keys(KIND_LABEL) as QuestionKind[]).map((k) => (
          <button key={k} type="button" role="radio" aria-checked={form.kind === k} data-ripple onClick={() => setKind(k)}
            className={"rounded-md px-2 py-1.5 text-xs font-medium transition-colors " +
              (form.kind === k ? "bg-panel text-fg shadow-sm" : "text-fg-muted hover:text-fg")}>
            {KIND_LABEL[k]}
          </button>
        ))}
      </div>

      <div>
        <MarkdownField label="Question" value={form.prompt} onChange={(prompt) => patch({ prompt })} rows={3}
          maxLength={5000} invalid={Boolean(errors.prompt)}
          placeholder={form.kind === "true_false" ? "A statement that is true or false"
            : form.kind === "lab" ? "The task, e.g. PC1 can't reach the server. Find the two faults and repair them."
            : form.kind === "ai_answer" ? "e.g. A colleague asked an AI assistant for help. Judge each part of its answer."
            : "e.g. Which command shows a router's OSPF neighbors?"} />
        {errors.prompt && <p role="alert" className="mt-1 text-[11px] text-danger">{errors.prompt}</p>}
      </div>

      <label className="flex flex-col gap-1">
        <span className={LABEL}>Exhibit <span className="font-normal normal-case">(optional)</span></span>
        <textarea value={form.exhibit} onChange={(e) => patch({ exhibit: e.target.value })} rows={form.exhibit ? 7 : 2}
          maxLength={20000} spellCheck={false} placeholder="Paste console output or a configuration here"
          className={FIELD + " resize-y whitespace-pre font-mono text-[12px]"} />
      </label>

      <DiagramField diagram={form.diagram} error={errors.diagram} onChange={(diagram) => patch({ diagram })} />
      <CaptureField capture={form.capture} error={errors.capture_id} onChange={(capture) => patch({ capture })} />

      {form.kind === "lab" && (
        <LabAnswer form={form} question={question} errors={errors} patch={patch} onDialog={onDialog} />
      )}
      {!choices && form.kind !== "lab" && <AnswerRows form={form} errors={errors} patch={patch} />}
      {choices && <fieldset className="space-y-1.5">
        <legend className={LABEL + " mb-1.5"}>
          {form.kind === "multiple" ? "Options: mark every correct one" : "Options: mark the correct one"}
        </legend>
        {options.map((o, i) => (
          <div key={i} className="flex items-center gap-2">
            <input type={form.kind === "multiple" ? "checkbox" : "radio"} name="correct" checked={o.correct}
              onChange={(e) => setOption(i, { correct: form.kind === "multiple" ? e.target.checked : true })}
              aria-label={`Option ${i + 1} is correct`} className="size-4 shrink-0 accent-[var(--status-success)]" />
            {form.kind === "true_false" ? (
              <span className="py-1 text-[13px] text-fg">{o.text}</span>
            ) : (
              <>
                <input value={o.text} onChange={(e) => setOption(i, { text: e.target.value })} maxLength={1000}
                  aria-label={`Option ${i + 1}`} placeholder={`Option ${"ABCDEFGHIJ"[i]}`}
                  className={FIELD + (o.correct ? " border-ok/50 bg-ok/5" : "")} />
                <div className="flex shrink-0">
                  <IconButton label={`Move option ${i + 1} up`} disabled={i === 0} onClick={() => move(i, -1)}><ArrowUp size={13} /></IconButton>
                  <IconButton label={`Move option ${i + 1} down`} disabled={i === options.length - 1} onClick={() => move(i, 1)}><ArrowDown size={13} /></IconButton>
                  <IconButton label={`Remove option ${i + 1}`} disabled={options.length <= 2}
                    onClick={() => patch({ options: options.filter((_, n) => n !== i) })}><Trash2 size={13} /></IconButton>
                </div>
              </>
            )}
          </div>
        ))}
        {form.kind !== "true_false" && (
          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <button type="button" data-ripple disabled={options.length >= MAX_OPTIONS}
              onClick={() => patch({ options: [...options, blank()] })}
              className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-accent hover:bg-accent-subtle disabled:opacity-50">
              <Plus size={13} aria-hidden="true" /> Add option
            </button>
            <label className="flex items-center gap-2 text-xs text-fg-muted">
              <input type="checkbox" checked={!form.shuffle} onChange={(e) => patch({ shuffle: !e.target.checked })} />
              Keep options in this order
            </label>
          </div>
        )}
        {errors.options && <p role="alert" className="text-[11px] text-danger">{errors.options}</p>}
      </fieldset>}

      <MarkdownField label={<>Explanation <span className="font-normal normal-case">(optional)</span></>}
        value={form.explanation} onChange={(explanation) => patch({ explanation })} rows={3} maxLength={5000}
        placeholder="Why the answer is right and the others aren't" />

      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Certification</span>
          <select value={form.track} onChange={(e) => patch({ track: e.target.value, domain: "" })} className={FIELD}>
            <option value="">None</option>
            {blueprints.map((b) => <option key={b.id} value={b.id}>{b.name}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Domain</span>
          <select value={form.domain} onChange={(e) => patch({ domain: e.target.value })} className={FIELD}
            disabled={!form.track} aria-invalid={errors.domain ? true : undefined}>
            <option value="">Not set</option>
            {domains.map((d) => <option key={d.id} value={d.id}>{d.id}. {d.name}</option>)}
          </select>
        </label>
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Topic</span>
          <input value={form.topic} onChange={(e) => patch({ topic: e.target.value })} maxLength={80} list="question-topics"
            placeholder="e.g. OSPF" className={FIELD} />
          <datalist id="question-topics">{topics.map((t) => <option key={t} value={t} />)}</datalist>
        </label>
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Difficulty</span>
          <select value={form.difficulty} className={FIELD}
            onChange={(e) => patch({ difficulty: e.target.value as QuestionInput["difficulty"] })}>
            {Object.entries(DIFFICULTY_LABEL).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </label>
      </div>
      <label className="flex items-center gap-2 text-xs text-fg">
        <input type="checkbox" checked={form.shared} onChange={(e) => patch({ shared: e.target.checked })} />
        Share with other instructors, once it&apos;s published
      </label>

      <div className="rounded-lg border border-line">
        <button type="button" aria-expanded={preview} data-ripple onClick={() => setPreview((p) => !p)}
          className="flex w-full items-center gap-1.5 rounded-lg px-3 py-2 text-left text-xs font-medium text-fg-muted hover:bg-overlay">
          <Eye size={13} aria-hidden="true" /> {preview ? "Hide preview" : "Preview as a student"}
        </button>
        {preview && (
          <div className="border-t border-line p-4">
            {form.prompt.trim() && (shown.options.length || form.kind === "lab") ? (
              // The numbers of a subnetting problem are only made when a student starts.
              <QuestionView {...shown} exhibit={form.exhibit} diagram={form.diagram}
                capture={form.capture && captureHref(form.capture.id)} answer={[]}
                correct={form.kind === "subnet" ? null : shown.correct} explanation={form.explanation}>
                {form.kind === "lab" && <LabCard />}
              </QuestionView>
            ) : <p className="text-xs italic text-fg-subtle">Write the question and its options first.</p>}
          </div>
        )}
      </div>

      {question?.status === "review" && (
        <p className="text-[11px] text-fg-muted">
          Waiting for a review by {question.reviewer?.full_name || question.reviewer?.email || "a colleague"}. Saving keeps it
          there with your changes; publishing it ends the review.
        </p>
      )}
      {question && question.exam_count > 0 && (
        <p className="text-[11px] text-fg-muted">
          Used in {question.exam_count} {question.exam_count === 1 ? "exam" : "exams"}. Those keep the version they have
          until you update them.
        </p>
      )}
      {Object.keys(errors).length > 0 && (
        <p ref={errorRef} role="alert" className="text-xs text-danger">{Object.values(errors).join(" ")}</p>
      )}
    </DialogFrame>
  );
}
