"use client";

/**
 * One question: the text, its exhibit, and the options to tick, items to
 * place or fields to fill in.  A lab question's way into its lab is given
 * as ``children``.
 *
 * The same component shows a question everywhere, so what an instructor
 * previews is what a student gets: answering it (``onChange``), or reading
 * it with the correct options marked (``correct``), in an instructor's
 * preview or a student's review.
 */

import { useId } from "react";
import { Check, Lightbulb, X } from "lucide-react";
import { Markdown } from "@/components/ui/Markdown";
import type { Diagram } from "@/lib/diagram";
import type { AnswerField, QuestionKind } from "@/lib/exams-api";
import { AiAnswer } from "./AiAnswer";
import { DiagramView } from "./Diagram";
import { PacketCapture } from "./PacketCapture";
import { PlaceItems } from "./PlaceItems";
import { TypedFields } from "./TypedFields";

const LETTERS = "ABCDEFGHIJ";
const NUMBER_WORDS = ["", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"];

/** The answer after picking an option: clicked, or by its number on the keyboard. */
export function pickOption(kind: QuestionKind, choose: number, answer: string[], id: string): string[] {
  if (kind !== "multiple") return [id];
  if (answer.includes(id)) return answer.filter((a) => a !== id);
  return answer.length < choose ? [...answer, id] : answer;
}

export function Exhibit({ text }: { text: string }) {
  if (!text) return null;
  return (
    <figure className="overflow-hidden rounded-lg border border-line">
      <figcaption className="border-b border-line bg-overlay px-3 py-1 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
        Exhibit
      </figcaption>
      <pre tabIndex={0} className="max-h-96 overflow-auto bg-terminal px-3.5 py-3 font-mono text-[12px] leading-relaxed text-screen-fg">
        {text}
      </pre>
    </figure>
  );
}

export function QuestionView({
  kind, prompt, exhibit, diagram, capture, options, choose, targets, many, fields, aiRequest, answer, correct, right, notes,
  explanation, disabled, onChange, children,
}: {
  kind: QuestionKind;
  prompt: string;
  exhibit: string;
  diagram?: Diagram | null;
  /** Where the packets shown with it are. */
  capture?: string | null;
  options: { id: string; text: string }[];
  /** How many options to choose, or items to place. */
  choose: number;
  /** Drag and drop and ordering: the places.  AI answers: the verdicts. */
  targets?: { id: string; text: string }[];
  many?: boolean;
  /** Typed answers. */
  fields?: Record<string, AnswerField>;
  /** AI answers: what the assistant was asked, and why each part is what it is. */
  aiRequest?: string;
  notes?: Record<string, string>;
  answer: string[];
  /** The correct answer, when it may be shown. */
  correct?: string[] | null;
  /** The fields answered correctly. */
  right?: string[];
  explanation?: string;
  disabled?: boolean;
  onChange?: (answer: string[]) => void;
  children?: React.ReactNode;
}) {
  const name = useId();
  const multiple = kind === "multiple";
  const full = multiple && answer.length >= choose;
  const placing = kind === "match" || kind === "order";
  const typing = kind === "blank" || kind === "subnet";
  const judging = kind === "ai_answer";

  function pick(id: string) {
    onChange?.(pickOption(kind, choose, answer, id));
  }

  return (
    <div className="space-y-4">
      <Markdown className="text-[15px]">{prompt}</Markdown>
      <DiagramView diagram={diagram} />
      <PacketCapture from={capture} />
      <Exhibit text={exhibit} />

      {judging && (
        <AiAnswer request={aiRequest ?? ""} parts={options} verdicts={targets ?? []} answer={answer} correct={correct}
          notes={notes} disabled={disabled} onChange={onChange} />
      )}
      {placing && (
        <fieldset className="min-w-0" disabled={disabled}>
          <legend className="mb-2 text-xs font-medium text-fg-muted">
            {kind === "order" ? "Put the items in order." : many ? "Sort the items into the groups." : "Match the items with the places."}
            {kind === "match" && options.length > choose && " Not every item is used."}
            {onChange && !correct && " Drag an item, or select it and then its place."}
          </legend>
          <PlaceItems items={options} targets={targets ?? []} many={Boolean(many)} ordered={kind === "order"}
            answer={answer} correct={correct} onChange={disabled ? undefined : onChange} />
        </fieldset>
      )}
      {typing && (
        <TypedFields options={options} fields={fields ?? {}} answer={answer} correct={correct} right={right}
          disabled={disabled} onChange={onChange} />
      )}
      {children}
      {!placing && !typing && !judging && kind !== "lab" && <fieldset className="space-y-2" disabled={disabled || !onChange}>
        <legend className="mb-2 text-xs font-medium text-fg-muted">
          {multiple ? `Choose ${NUMBER_WORDS[choose] ?? choose}.` : kind === "true_false" ? "True or false?" : "Choose one."}
          {multiple && onChange && !correct && answer.length > 0 && (
            <span className="ml-1 font-normal tabular-nums" aria-live="polite">
              {answer.length} of {choose} chosen{full && options.length > choose ? ". To change one, click it again first." : "."}
            </span>
          )}
        </legend>
        {options.map((o, i) => {
          const chosen = answer.includes(o.id);
          const right = correct?.includes(o.id);
          const tone = correct
            ? right ? "border-ok/50 bg-ok/5" : chosen ? "border-danger/50 bg-danger/5" : "border-line bg-panel"
            : chosen ? "border-accent bg-accent-subtle/50" : "border-line bg-panel hover:border-accent/60 hover:bg-overlay/60";
          const blocked = !chosen && full;
          return (
            <label key={o.id} data-ripple={onChange && !disabled && !blocked ? "" : undefined}
              className={"relative flex items-start gap-3 overflow-hidden rounded-lg border px-3.5 py-2.5 transition-colors " +
                "has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-accent " + tone +
                (onChange && !disabled ? (blocked ? " cursor-not-allowed opacity-60" : " cursor-pointer") : "")}>
              <input type={multiple ? "checkbox" : "radio"} name={name} checked={chosen} disabled={blocked}
                onChange={() => pick(o.id)} className="sr-only" />
              <span aria-hidden="true"
                className={"mt-px flex size-5.5 shrink-0 items-center justify-center border text-[11px] font-semibold " +
                  (multiple ? "rounded-md " : "rounded-full ") +
                  (chosen ? "border-accent bg-accent text-white" : "border-line bg-surface text-fg-muted")}>
                {LETTERS[i]}
              </span>
              <span className="min-w-0 flex-1 whitespace-pre-wrap break-words text-sm leading-relaxed text-fg">{o.text}</span>
              {correct && right && (
                <span className="mt-0.5 inline-flex shrink-0 items-center gap-1 text-[11px] font-semibold text-ok">
                  <Check size={13} aria-hidden="true" /> Correct
                </span>
              )}
              {correct && chosen && !right && (
                <span className="mt-0.5 inline-flex shrink-0 items-center gap-1 text-[11px] font-semibold text-danger">
                  <X size={13} aria-hidden="true" /> Wrong
                </span>
              )}
            </label>
          );
        })}
      </fieldset>}

      {correct && explanation && (
        <div className="rounded-lg border border-accent/25 bg-accent-subtle/40 px-3.5 py-3">
          <p className="mb-1 flex items-center gap-1.5 text-xs font-semibold text-accent">
            <Lightbulb size={13} aria-hidden="true" /> Explanation
          </p>
          <Markdown>{explanation}</Markdown>
        </div>
      )}
    </div>
  );
}
