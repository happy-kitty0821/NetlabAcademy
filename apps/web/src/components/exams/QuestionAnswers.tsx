"use client";

/**
 * The part of the question form that says what the right answer is, for
 * drag and drop, ordering, typed and subnetting questions, and AI answers.
 */

import { ArrowDown, ArrowUp, Plus, Trash2 } from "lucide-react";
import { FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { MarkdownField } from "@/components/ui/Markdown";
import { SUBNET_LABEL, VERDICTS, type AnswerOption, type QuestionInput, type SubnetAsk } from "@/lib/exams-api";

const MAX_ITEMS = 10;
const MAX_TARGETS = 8;
const MAX_FIELDS = 6;

const option = (extra: Partial<AnswerOption> = {}): AnswerOption => ({ text: "", correct: false, ...extra });
export const SUBNET_PROMPT = "A host has the address **{address}/{prefix}**. Work out the details of its subnet.";

/** What changes in the form when a question becomes another type; texts are kept where they fit. */
export function asKind(form: QuestionInput, kind: QuestionInput["kind"]): Partial<QuestionInput> {
  const texts = ["blank", "subnet", "true_false", "lab"].includes(form.kind) ? [] : form.options.filter((o) => o.text.trim());
  const atLeast = (n: number) => [...texts.map((o) => option({ text: o.text, correct: o.correct })),
    ...Array.from({ length: Math.max(0, n - texts.length) }, () => option())];
  const clear = { targets: [], subnet: null, lab: null, lab_id: undefined, checks: [], ai_request: "" };
  switch (kind) {
    case "match":
      return { ...clear, kind, options: atLeast(4).map((o) => ({ ...o, correct: false, target: null })), targets: [{ text: "" }, { text: "" }] };
    case "order":
      return { ...clear, kind, options: atLeast(4).map((o) => ({ ...o, correct: false })) };
    case "blank":
      return { ...clear, kind, options: [option({ accept: [], type: "text" })] };
    case "subnet":
      return {
        ...clear, kind, options: [], prompt: form.prompt.trim() ? form.prompt : SUBNET_PROMPT,
        subnet: { ask: ["network", "broadcast", "first", "last"], min: 24, max: 30 },
      };
    case "lab":
      return { ...clear, kind, options: [] };
    case "ai_answer":
      return { ...clear, kind, options: atLeast(3).map((o) => ({ ...o, correct: false, verdict: "" })) };
    case "true_false":
      return { ...clear, kind, options: [option({ text: "True", correct: true }), option({ text: "False" })] };
    default: {
      const first = texts.findIndex((o) => o.correct);
      return { ...clear, kind, options: atLeast(4).map((o, i) => (kind === "single" ? { ...o, correct: i === first } : o)) };
    }
  }
}

/** The form without the rows nobody filled in. */
export function withoutEmptyRows(form: QuestionInput): QuestionInput {
  if (form.kind === "match") {
    const targets = form.targets.filter((t) => t.text.trim());
    const place = (n: number | null | undefined) => {
      const at = n == null ? -1 : targets.indexOf(form.targets[n]);
      return at < 0 ? null : at;
    };
    return { ...form, targets, options: form.options.filter((o) => o.text.trim()).map((o) => ({ ...o, target: place(o.target) })) };
  }
  if (form.kind === "blank") {
    const used = form.options.filter((o) => o.text.trim() || o.accept?.some((a) => a.trim()));
    return { ...form, options: used.length ? used : form.options.slice(0, 1) };
  }
  return { ...form, options: form.options.filter((o) => o.text.trim() || o.correct) };
}

const swap = <T,>(rows: T[], a: number, b: number) => {
  const next = [...rows];
  [next[a], next[b]] = [next[b], next[a]];
  return next;
};

export function AnswerRows({ form, errors, patch }: {
  form: QuestionInput;
  errors: Record<string, string>;
  patch: (changes: Partial<QuestionInput>) => void;
}) {
  const set = (index: number, changes: Partial<AnswerOption>) =>
    patch({ options: form.options.map((o, i) => (i === index ? { ...o, ...changes } : o)) });
  const problem = errors.targets ?? errors.options ?? errors.subnet;

  return (
    <fieldset className="space-y-3">
      {form.kind === "match" && <Match form={form} patch={patch} set={set} />}
      {form.kind === "order" && <Order form={form} patch={patch} set={set} />}
      {form.kind === "blank" && <Blank form={form} patch={patch} set={set} />}
      {form.kind === "subnet" && <Subnet form={form} patch={patch} />}
      {form.kind === "ai_answer" && <AiParts form={form} patch={patch} set={set} />}
      {problem && <p role="alert" className="text-[11px] text-danger">{problem}</p>}
    </fieldset>
  );
}

type RowsProps = {
  form: QuestionInput;
  patch: (changes: Partial<QuestionInput>) => void;
  set: (index: number, changes: Partial<AnswerOption>) => void;
};

function Match({ form, patch, set }: RowsProps) {
  const { options, targets } = form;
  function removeTarget(index: number) {
    patch({
      targets: targets.filter((_, i) => i !== index),
      options: options.map((o) => ({ ...o, target: o.target == null || o.target === index ? null : o.target - (o.target > index ? 1 : 0) })),
    });
  }
  return (
    <>
      <legend className={LABEL + " mb-1.5"}>Targets and items</legend>
      <div className="space-y-1.5">
        <p className="text-xs text-fg-muted">Targets: where items go. Give one several items to make it a group.</p>
        {targets.map((t, i) => (
          <div key={i} className="flex items-center gap-2">
            <input value={t.text} maxLength={1000} aria-label={`Target ${i + 1}`} placeholder={`Target ${i + 1}`} className={FIELD}
              onChange={(e) => patch({ targets: targets.map((x, n) => (n === i ? { ...x, text: e.target.value } : x)) })} />
            <IconButton label={`Remove target ${i + 1}`} disabled={targets.length <= 2} onClick={() => removeTarget(i)}><Trash2 size={13} /></IconButton>
          </div>
        ))}
        <Add disabled={targets.length >= MAX_TARGETS} onClick={() => patch({ targets: [...targets, { text: "" }] })}>Add target</Add>
      </div>
      <div className="space-y-1.5">
        <p className="text-xs text-fg-muted">Items to drag, shown to each student in a random order.</p>
        {options.map((o, i) => (
          <div key={i} className="flex flex-wrap items-center gap-2 sm:flex-nowrap">
            <input value={o.text} maxLength={1000} aria-label={`Item ${i + 1}`} placeholder={`Item ${i + 1}`} className={FIELD}
              onChange={(e) => set(i, { text: e.target.value })} />
            <select value={o.target ?? ""} aria-label={`Where item ${i + 1} goes`} className={FIELD + " min-w-0 flex-1 sm:w-56 sm:flex-none"}
              onChange={(e) => set(i, { target: e.target.value === "" ? null : Number(e.target.value) })}>
              <option value="">Not used (a distractor)</option>
              {targets.map((t, n) => <option key={n} value={n}>{t.text.trim() || `Target ${n + 1}`}</option>)}
            </select>
            <IconButton label={`Remove item ${i + 1}`} disabled={options.length <= 2}
              onClick={() => patch({ options: options.filter((_, n) => n !== i) })}><Trash2 size={13} /></IconButton>
          </div>
        ))}
        <Add disabled={options.length >= MAX_ITEMS} onClick={() => patch({ options: [...options, option({ target: null })] })}>Add item</Add>
      </div>
    </>
  );
}

function Order({ form, patch, set }: RowsProps) {
  const { options } = form;
  return (
    <>
      <legend className={LABEL + " mb-1.5"}>Items, in the right order</legend>
      <div className="space-y-1.5">
        {options.map((o, i) => (
          <div key={i} className="flex items-center gap-2">
            <span className="w-5 shrink-0 text-right text-xs font-semibold tabular-nums text-fg-muted">{i + 1}</span>
            <input value={o.text} maxLength={1000} aria-label={`Item ${i + 1}`} placeholder={`Item ${i + 1}`} className={FIELD}
              onChange={(e) => set(i, { text: e.target.value })} />
            <div className="flex shrink-0">
              <IconButton label={`Move item ${i + 1} up`} disabled={i === 0} onClick={() => patch({ options: swap(options, i, i - 1) })}><ArrowUp size={13} /></IconButton>
              <IconButton label={`Move item ${i + 1} down`} disabled={i === options.length - 1} onClick={() => patch({ options: swap(options, i, i + 1) })}><ArrowDown size={13} /></IconButton>
              <IconButton label={`Remove item ${i + 1}`} disabled={options.length <= 2}
                onClick={() => patch({ options: options.filter((_, n) => n !== i) })}><Trash2 size={13} /></IconButton>
            </div>
          </div>
        ))}
        <Add disabled={options.length >= MAX_ITEMS} onClick={() => patch({ options: [...options, option()] })}>Add item</Add>
        <p className="text-[11px] text-fg-muted">Students always get them in another order.</p>
      </div>
    </>
  );
}

function Blank({ form, patch, set }: RowsProps) {
  const { options } = form;
  return (
    <>
      <legend className={LABEL + " mb-1.5"}>Answers to type</legend>
      {options.map((o, i) => {
        const kind = o.type ?? "text";
        return (
          <div key={i} className="space-y-2 rounded-lg border border-line p-3">
            <div className="flex flex-wrap items-end gap-2 sm:flex-nowrap">
              <label className="flex min-w-0 flex-1 basis-48 flex-col gap-1">
                <span className={LABEL}>Label {options.length === 1 && <span className="font-normal normal-case">(optional)</span>}</span>
                <input value={o.text} maxLength={1000} className={FIELD} placeholder="e.g. Network address"
                  onChange={(e) => set(i, { text: e.target.value })} />
              </label>
              <label className="flex flex-col gap-1">
                <span className={LABEL}>Type</span>
                <select value={kind} className={FIELD} onChange={(e) => set(i, { type: e.target.value as AnswerOption["type"] })}>
                  <option value="text">Text</option>
                  <option value="number">Number</option>
                  <option value="ip">IP address or mask</option>
                </select>
              </label>
              {options.length > 1 && (
                <IconButton label={`Remove answer ${i + 1}`}
                  onClick={() => patch({ options: options.filter((_, n) => n !== i) })}><Trash2 size={13} /></IconButton>
              )}
            </div>
            <label className="flex flex-col gap-1">
              <span className={LABEL}>Accepted answers, one per line</span>
              <textarea value={(o.accept ?? []).join("\n")} rows={Math.max(2, (o.accept ?? []).length)} spellCheck={false}
                className={FIELD + " resize-y font-mono text-[12px]"}
                placeholder={kind === "ip" ? "255.255.255.0" : kind === "number" ? "254" : "show ip route\nsh ip ro"}
                onChange={(e) => set(i, { accept: e.target.value.split("\n") })} />
            </label>
            {kind === "number" ? (
              <div className="grid grid-cols-2 gap-2">
                <label className="flex flex-col gap-1">
                  <span className={LABEL}>May be off by</span>
                  <input type="number" min={0} step="any" value={o.tolerance || ""} placeholder="0" className={FIELD}
                    onChange={(e) => set(i, { tolerance: Number(e.target.value) || 0 })} />
                </label>
                <label className="flex flex-col gap-1">
                  <span className={LABEL}>Unit <span className="font-normal normal-case">(optional)</span></span>
                  <input value={o.unit ?? ""} maxLength={20} placeholder="e.g. Mbps" className={FIELD}
                    onChange={(e) => set(i, { unit: e.target.value })} />
                </label>
              </div>
            ) : (
              <p className="text-[11px] text-fg-muted">
                {kind === "ip"
                  ? "Other ways to write the same address are accepted too. Add /24 as well if it counts as 255.255.255.0."
                  : "Capitals and extra spaces don't matter. Add a command's short forms if they count."}
              </p>
            )}
          </div>
        );
      })}
      <Add disabled={options.length >= MAX_FIELDS} onClick={() => patch({ options: [...options, option({ accept: [], type: "text" })] })}>Add answer</Add>
    </>
  );
}

function AiParts({ form, patch, set }: RowsProps) {
  const { options } = form;
  return (
    <>
      <legend className={LABEL + " mb-1.5"}>The AI assistant&apos;s answer</legend>
      <p className="text-xs text-fg-muted">
        Write what someone asked an AI assistant and what it answered, split into parts. Students say which parts are
        correct, risky or wrong. The text is yours: no AI is used in the exam.
      </p>
      <MarkdownField label={<>What it was asked <span className="font-normal normal-case">(optional)</span></>}
        value={form.ai_request} onChange={(ai_request) => patch({ ai_request })} rows={2} maxLength={5000}
        placeholder="e.g. Write a configuration that lets PC1 reach the Internet" />
      {options.map((o, i) => (
        <div key={i} className="space-y-2 rounded-lg border border-line p-3">
          <div className="flex items-center gap-1">
            <span className={LABEL + " flex-1"}>Part {i + 1}</span>
            <IconButton label={`Move part ${i + 1} up`} disabled={i === 0} onClick={() => patch({ options: swap(options, i, i - 1) })}><ArrowUp size={13} /></IconButton>
            <IconButton label={`Move part ${i + 1} down`} disabled={i === options.length - 1} onClick={() => patch({ options: swap(options, i, i + 1) })}><ArrowDown size={13} /></IconButton>
            <IconButton label={`Remove part ${i + 1}`} disabled={options.length <= 2}
              onClick={() => patch({ options: options.filter((_, n) => n !== i) })}><Trash2 size={13} /></IconButton>
          </div>
          <textarea value={o.text} rows={Math.min(8, Math.max(2, o.text.split("\n").length))} maxLength={1000} spellCheck={false}
            aria-label={`Text of part ${i + 1}`} placeholder={"Text, or a configuration between ``` lines"}
            className={FIELD + " resize-y"} onChange={(e) => set(i, { text: e.target.value })} />
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-[9rem_1fr]">
            <select value={o.verdict ?? ""} aria-label={`Part ${i + 1} is`} className={FIELD}
              onChange={(e) => set(i, { verdict: e.target.value as AnswerOption["verdict"] })}>
              <option value="">This part is…</option>
              {VERDICTS.map((v) => <option key={v.id} value={v.id}>{v.text}</option>)}
            </select>
            <input value={o.note ?? ""} maxLength={1000} aria-label={`Why part ${i + 1} is`} placeholder="Why, shown with the answers (optional)"
              className={FIELD} onChange={(e) => set(i, { note: e.target.value })} />
          </div>
        </div>
      ))}
      <Add disabled={options.length >= MAX_ITEMS} onClick={() => patch({ options: [...options, option({ verdict: "" })] })}>Add part</Add>
      <p className="text-[11px] text-fg-muted">
        Risky means it would work, but isn&apos;t safe or wise: secrets sent to the assistant, a step that cuts you off, or a
        change nobody checks. The parts stay in this order.
      </p>
    </>
  );
}

function Subnet({ form, patch }: Omit<RowsProps, "set">) {
  const subnet = form.subnet ?? { ask: [], min: 24, max: 30 };
  const change = (changes: Partial<typeof subnet>) => patch({ subnet: { ...subnet, ...changes } });
  const prefixes = Array.from({ length: 23 }, (_, i) => i + 8);
  return (
    <>
      <legend className={LABEL + " mb-1.5"}>What to work out</legend>
      <p className="text-xs text-fg-muted">
        Every student gets a different private address. In the question, <code className="font-mono">{"{address}"}</code>,{" "}
        <code className="font-mono">{"{prefix}"}</code> and <code className="font-mono">{"{mask}"}</code> are replaced by their numbers.
      </p>
      <div className="grid grid-cols-1 gap-1.5 sm:grid-cols-2">
        {(Object.entries(SUBNET_LABEL) as [SubnetAsk, string][]).map(([id, label]) => (
          <label key={id} className="flex items-center gap-2 text-xs text-fg">
            <input type="checkbox" checked={subnet.ask.includes(id)}
              onChange={(e) => change({ ask: e.target.checked ? [...subnet.ask, id] : subnet.ask.filter((a) => a !== id) })} />
            {label}
          </label>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-3">
        {(["min", "max"] as const).map((name) => (
          <label key={name} className="flex flex-col gap-1">
            <span className={LABEL}>{name === "min" ? "Shortest prefix" : "Longest prefix"}</span>
            <select value={subnet[name]} className={FIELD} onChange={(e) => change({ [name]: Number(e.target.value) })}>
              {prefixes.map((p) => <option key={p} value={p}>/{p}</option>)}
            </select>
          </label>
        ))}
      </div>
    </>
  );
}

function Add({ disabled, onClick, children }: { disabled: boolean; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" data-ripple disabled={disabled} onClick={onClick}
      className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-accent hover:bg-accent-subtle disabled:opacity-50">
      <Plus size={13} aria-hidden="true" /> {children}
    </button>
  );
}

export function IconButton({ label, disabled, onClick, children }: {
  label: string; disabled?: boolean; onClick: () => void; children: React.ReactNode;
}) {
  return (
    <button type="button" aria-label={label} title={label} disabled={disabled} onClick={onClick}
      className="rounded p-1.5 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-30">
      {children}
    </button>
  );
}
