"use client";

/**
 * What someone asked an AI assistant and what it answered, in parts: the
 * student says of each part whether it is correct, risky or wrong.  The text
 * is the question author's; nothing here talks to a model.
 * The answer is ["part>verdict", ...].
 */

import { useId } from "react";
import { Check, X } from "lucide-react";
import { Markdown } from "@/components/ui/Markdown";
import { splitPair } from "./PlaceItems";

const CAPTION = "text-[11px] font-semibold uppercase tracking-wide text-fg-muted";

export function AiAnswer({ request, parts, verdicts, answer, correct, notes, disabled, onChange }: {
  request: string;
  parts: { id: string; text: string }[];
  verdicts: { id: string; text: string }[];
  answer: string[];
  correct?: string[] | null;
  /** Why each part is what it is, when it may be shown. */
  notes?: Record<string, string>;
  disabled?: boolean;
  onChange?: (answer: string[]) => void;
}) {
  const name = useId();
  const given = new Map(answer.map(splitPair));
  const right = new Map((correct ?? []).map(splitPair));
  const open = Boolean(onChange) && !disabled;

  function judge(part: string, verdict: string) {
    const next = new Map(given).set(part, verdict);
    onChange?.(parts.filter((p) => next.has(p.id)).map((p) => `${p.id}>${next.get(p.id)}`));
  }

  return (
    <div className="space-y-3">
      {request && (
        <section className="rounded-lg border border-line bg-surface px-3.5 py-3">
          <h3 className={CAPTION + " mb-1"}>What the AI assistant was asked</h3>
          <Markdown>{request}</Markdown>
        </section>
      )}
      <section className="rounded-lg border border-line">
        <div className="border-b border-line bg-overlay px-3.5 py-2">
          <h3 className={CAPTION}>What it answered</h3>
          {open && !correct && <p className="text-xs text-fg-muted">Say for each part whether it is correct, risky or wrong.</p>}
        </div>
        <ol className="divide-y divide-line">
          {parts.map((p, i) => {
            const chosen = given.get(p.id);
            const wanted = right.get(p.id);
            return (
              <li key={p.id} className="space-y-2.5 px-3.5 py-3">
                <Markdown>{p.text}</Markdown>
                <fieldset disabled={!open} className="min-w-0">
                  <legend className="sr-only">Part {i + 1} is</legend>
                  <div className="flex flex-wrap items-center gap-1.5">
                    {verdicts.map((v) => {
                      const on = chosen === v.id;
                      const good = correct && wanted === v.id;
                      const tone = correct
                        ? good ? "border-ok/50 bg-ok/10 text-ok" : on ? "border-danger/50 bg-danger/10 text-danger" : "border-line text-fg-subtle"
                        : on ? "border-accent bg-accent text-white" : "border-line bg-panel text-fg hover:border-accent/60 hover:bg-overlay";
                      return (
                        <label key={v.id} data-ripple={open ? "" : undefined}
                          className={"relative inline-flex items-center gap-1 overflow-hidden rounded-full border px-3 py-1 text-xs font-medium transition-colors " +
                            "has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-accent " + tone + (open ? " cursor-pointer" : "")}>
                          <input type="radio" name={`${name}-${p.id}`} checked={on} onChange={() => judge(p.id, v.id)} className="sr-only" />
                          {good && <Check size={12} aria-hidden="true" />}
                          {correct && on && !good && <X size={12} aria-hidden="true" />}
                          {v.text}
                          {good && <span className="sr-only">: the right choice</span>}
                          {correct && on && !good && <span className="sr-only">: chosen, not right</span>}
                        </label>
                      );
                    })}
                    {correct && !chosen && Boolean(answer.length) && <span className="text-xs text-danger">Not judged</span>}
                  </div>
                </fieldset>
                {correct && notes?.[p.id] && <p className="whitespace-pre-wrap text-xs leading-relaxed text-fg-muted">{notes[p.id]}</p>}
              </li>
            );
          })}
        </ol>
      </section>
    </div>
  );
}
