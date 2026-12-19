"use client";

/**
 * The questions of an attempt at a glance: a numbered button each, coloured
 * by how far it is, and the list a student looks over before handing in.
 */

import { useState } from "react";
import { ArrowLeft, CheckCircle2, ChevronRight, CircleDashed, Flag, PencilLine, Send } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { plainText, plural, type AttemptItem } from "@/lib/exams-api";

type State = "done" | "part" | "todo" | "right" | "partly" | "wrong" | "open";

const STATE: Record<State, { text: string; tile: string }> = {
  done: { text: "answered", tile: "border-accent/40 bg-accent-subtle text-accent" },
  part: { text: "partly answered", tile: "border-dashed border-accent text-accent" },
  todo: { text: "not answered", tile: "border-line text-fg-muted hover:bg-overlay" },
  right: { text: "right", tile: "border-ok/40 bg-ok/10 text-ok" },
  partly: { text: "partly right", tile: "border-warn/40 bg-warn/10 text-warn" },
  wrong: { text: "not right", tile: "border-danger/40 bg-danger/10 text-danger" },
  // Being checked, or left out of the score.
  open: { text: "no score", tile: "border-line bg-overlay text-fg-muted" },
};

function stateOf(i: AttemptItem): State {
  if (i.result) {
    const { credit, excluded } = i.result;
    if (credit === null || excluded) return "open";
    return credit === 1 ? "right" : credit > 0 ? "partly" : "wrong";
  }
  return i.answer.length >= i.choose ? "done" : i.answer.length ? "part" : "todo";
}

export const isDone = (i: AttemptItem) => i.answer.length >= i.choose;

export function QuestionMap({ items, current, onGo, children }: {
  items: AttemptItem[];
  /** The index of the question on screen; left out in a review. */
  current?: number;
  onGo: (index: number) => void;
  children?: React.ReactNode;
}) {
  const reviewing = current === undefined;
  const legend: [State, string][] = reviewing
    ? [["right", "Right"], ["partly", "Partly"], ["wrong", "Wrong"]]
    : [["done", "Answered"], ["todo", "Not yet"]];
  return (
    <nav aria-label="Questions" className="rounded-xl border border-line bg-panel p-4">
      <h2 className="mb-3 text-sm font-semibold text-fg">Questions</h2>
      <ol className="grid grid-cols-[repeat(auto-fill,minmax(2.25rem,1fr))] gap-1.5">
        {items.map((i, n) => {
          const state = STATE[stateOf(i)];
          return (
            <li key={i.position}>
              <button type="button" onClick={() => onGo(n)} aria-current={n === current ? "step" : undefined} data-ripple
                aria-label={`Question ${i.position}, ${state.text}${i.flagged ? ", flagged" : ""}`}
                className={"relative h-9 w-full rounded-md border text-xs font-medium tabular-nums " + state.tile +
                  (n === current ? " ring-2 ring-accent ring-offset-1" : "")}>
                {i.position}
                {i.flagged && <Flag size={10} className="absolute right-0.5 top-0.5 fill-warn text-warn" aria-hidden="true" />}
              </button>
            </li>
          );
        })}
      </ol>
      <p className="mt-3 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-fg-muted" aria-hidden="true">
        {legend.map(([state, label]) => (
          <span key={state} className="inline-flex items-center gap-1">
            <span className={"size-2.5 rounded-sm border " + STATE[state].tile} /> {label}
          </span>
        ))}
        <span className="inline-flex items-center gap-1"><Flag size={10} className="fill-warn text-warn" /> Flagged</span>
      </p>
      {children}
    </nav>
  );
}

type Show = "all" | "open" | "flagged";

/** Before handing in: every question with its state, and a way back to each. */
export function AnswerCheck({ items, submitting, onGo, onBack, onSubmit }: {
  items: AttemptItem[];
  submitting: boolean;
  onGo: (index: number) => void;
  onBack: () => void;
  onSubmit: () => void;
}) {
  const open = items.filter((i) => !isDone(i));
  const flagged = items.filter((i) => i.flagged);
  const [show, setShow] = useState<Show>("all");
  const shown = show === "open" ? open : show === "flagged" ? flagged : items;

  return (
    <section className="rounded-xl border border-line bg-panel" aria-labelledby="answer-check-title">
      <div className="space-y-3 p-5">
        <div className="flex items-start gap-3">
          <span className={"inline-flex size-10 shrink-0 items-center justify-center rounded-lg " + (open.length ? "bg-warn/10 text-warn" : "bg-ok/10 text-ok")}>
            {open.length ? <CircleDashed size={19} aria-hidden="true" /> : <CheckCircle2 size={19} aria-hidden="true" />}
          </span>
          <div className="min-w-0">
            <h2 id="answer-check-title" tabIndex={-1} className="text-base font-semibold text-fg outline-none!">Review your answers</h2>
            <p className="text-sm text-fg-muted">
              {open.length ? `${plural(open.length, "question")} ${open.length === 1 ? "isn't" : "aren't"} fully answered.` : "Every question is answered."}
              {" "}Nothing is handed in until you submit.
            </p>
          </div>
        </div>
        <div role="group" aria-label="Which questions" className="flex flex-wrap gap-1.5">
          {([["all", "All", items], ["open", "Not finished", open], ["flagged", "Flagged", flagged]] as const).map(([id, label, some]) => (
            <button key={id} type="button" aria-pressed={show === id} data-ripple onClick={() => setShow(id)}
              className={"rounded-full border px-3 py-1 text-xs font-medium " +
                (show === id ? "border-accent/40 bg-accent-subtle text-accent" : "border-line text-fg-muted hover:bg-overlay")}>
              {label} <span className="tabular-nums">{some.length}</span>
            </button>
          ))}
        </div>
      </div>
      {shown.length === 0 ? (
        <p className="border-t border-line py-10 text-center text-sm text-fg-muted">
          {show === "open" ? "Nothing left to answer." : "No flagged questions."}
        </p>
      ) : (
        <ol className="divide-y divide-line border-t border-line">
          {shown.map((i) => {
            const state = stateOf(i);
            return (
              <li key={i.position}>
                <button type="button" data-ripple onClick={() => onGo(items.indexOf(i))}
                  className="group flex w-full items-center gap-3 px-5 py-2.5 text-left hover:bg-overlay/60">
                  <span className={"inline-flex size-8 shrink-0 items-center justify-center rounded-md border text-xs font-medium tabular-nums " + STATE[state].tile}>
                    {i.position}
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="line-clamp-2 text-sm text-fg group-hover:text-accent">{plainText(i.prompt)}</span>
                    <span className={"text-[11px] " + (isDone(i) ? "text-fg-muted" : "font-medium text-warn")}>
                      {i.lab && !isDone(i) ? (i.lab.opened ? "Lab opened, nothing saved yet" : "Lab not opened")
                        : state === "part" ? `${i.answer.length} of ${i.choose} answered`
                        : STATE[state].text.replace(/^./, (c) => c.toUpperCase())}
                    </span>
                  </span>
                  {i.flagged && <Flag size={13} className="shrink-0 fill-warn text-warn" aria-label="Flagged" />}
                  <ChevronRight size={14} className="shrink-0 text-fg-subtle" aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ol>
      )}
      <div className="sticky -bottom-6 flex items-center gap-2 rounded-b-xl border-t border-line bg-panel px-5 py-3">
        <Button size="sm" variant="secondary" data-ripple disabled={submitting} onClick={onBack}>
          <ArrowLeft size={13} aria-hidden="true" /> Keep working
        </Button>
        <span className="flex-1" />
        {open.length > 0 && (
          <div className="hidden sm:block">
            <Button size="sm" variant="ghost" data-ripple disabled={submitting} onClick={() => onGo(items.indexOf(open[0]))}>
              <PencilLine size={13} aria-hidden="true" /> Go to question {open[0].position}
            </Button>
          </div>
        )}
        <Button size="sm" data-ripple loading={submitting} onClick={onSubmit}>
          <Send size={13} aria-hidden="true" /> Submit exam
        </Button>
      </div>
    </section>
  );
}
