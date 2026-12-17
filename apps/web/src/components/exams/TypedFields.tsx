"use client";

/**
 * Questions answered by typing: fill in the blank, and subnetting problems.
 * The answer is ["field>what was typed", ...], without the empty ones.
 */

import { Check, X } from "lucide-react";
import type { AnswerField } from "@/lib/exams-api";
import { splitPair } from "./PlaceItems";

const HINT: Record<AnswerField["type"], string> = { text: "Type your answer", number: "Number", ip: "e.g. 192.168.1.0" };

export function TypedFields({ options, fields, answer, correct, right, disabled, onChange }: {
  options: { id: string; text: string }[];
  fields: Record<string, AnswerField>;
  answer: string[];
  correct?: string[] | null;
  /** The fields answered correctly, when it may be shown. */
  right?: string[];
  disabled?: boolean;
  onChange?: (answer: string[]) => void;
}) {
  const typed = new Map(answer.map(splitPair));
  const answers = new Map((correct ?? []).map(splitPair));

  function type(id: string, value: string) {
    const next = new Map(typed).set(id, value);
    onChange?.(options.filter((o) => next.get(o.id)?.trim()).map((o) => `${o.id}>${next.get(o.id)}`));
  }

  return (
    <div className="space-y-3">
      {options.map((o) => {
        const { type: kind, unit } = fields[o.id] ?? { type: "text", unit: "" };
        const value = typed.get(o.id) ?? "";
        const good = right?.includes(o.id);
        return (
          <label key={o.id} className="block max-w-md">
            <span className="mb-1 block text-sm text-fg">{o.text || "Your answer"}</span>
            {onChange || value ? (
              <span className="flex items-center gap-2">
                <input value={value} onChange={(e) => type(o.id, e.target.value)} maxLength={200}
                  readOnly={!onChange} disabled={disabled && !correct} placeholder={onChange ? HINT[kind] : undefined}
                  inputMode={kind === "number" ? "decimal" : undefined} autoComplete="off" autoCapitalize="off" spellCheck={false}
                  className={"w-full rounded-lg border bg-surface px-3 py-2 font-mono text-sm text-fg outline-none placeholder:text-fg-subtle focus:border-accent disabled:opacity-60 " +
                    (correct ? good ? "border-ok/50 bg-ok/5" : "border-danger/50 bg-danger/5" : "border-line")} />
                {unit && <span className="shrink-0 text-sm text-fg-muted">{unit}</span>}
                {correct && (good
                  ? <Check size={16} className="shrink-0 text-ok" aria-label="Correct" />
                  : <X size={16} className="shrink-0 text-danger" aria-label="Wrong" />)}
              </span>
            ) : !correct && (
              <span className="block rounded-lg border border-dashed border-line px-3 py-2 text-sm text-fg-subtle">{HINT[kind]}</span>
            )}
            {correct && !good && answers.has(o.id) && (
              <span className="mt-1 flex items-center gap-1.5 text-sm text-ok">
                <Check size={13} aria-hidden="true" /> Correct: <span className="break-all font-mono">{answers.get(o.id)}</span> {unit}
              </span>
            )}
          </label>
        );
      })}
    </div>
  );
}
