"use client";

/** For teachers: an assignment being checked, and an exam question to try. */

import { useEffect, useRef, useState } from "react";
import { Check, X } from "lucide-react";
import { cn } from "@/lib/utils";
import { useInView, useMotion } from "./motion";

const CHECKS = [
  { text: "PC1 has an address from DHCP", points: 2, ok: true },
  { text: "SW1 Gi0/1 is a trunk", points: 2, ok: true },
  { text: "R1 and R2 are OSPF neighbours, FULL", points: 3, ok: true },
  { text: "R1 translates PC1 on its way to 8.8.8.8", points: 3, ok: false },
  { text: "PC1 can ping PC2", points: 2, ok: true },
];
const TOTAL = CHECKS.reduce((n, c) => n + c.points, 0);

// From the starter question bank (public/samples/ccna-starter-questions.csv).
const QUESTION = {
  text: "A router has the routes below. Which one does it use for a packet to 10.1.1.130?",
  exhibit: "S*    0.0.0.0/0 [1/0] via 192.0.2.13\nS     10.0.0.0/8 [1/0] via 192.0.2.1\nO     10.1.0.0/16 [110/20] via 192.0.2.5\nO     10.1.1.0/25 [110/30] via 192.0.2.9",
  options: ["10.0.0.0/8 via 192.0.2.1", "10.1.0.0/16 via 192.0.2.5", "10.1.1.0/25 via 192.0.2.9", "0.0.0.0/0 via 192.0.2.13"],
  correct: 1,
  explanation: "The longest matching prefix wins. 10.1.1.0/25 only covers .0 to .127, so it doesn't match .130. The longest one that does is 10.1.0.0/16.",
};

export function Classroom() {
  return (
    <section className="bg-panel">
      <div className="mx-auto max-w-[1440px] px-5 py-20 sm:px-8 lg:py-28">
        <h2 className="land-display max-w-[18ch] text-[clamp(2.2rem,6vw,5rem)] leading-[0.95] text-ink">
          Teaching a class? Set it as homework
        </h2>
        <div className="mt-14 grid gap-x-16 gap-y-16 lg:grid-cols-2">
          <div className="min-w-0">
            <h3 className="text-xl font-bold text-ink">Labs that check themselves</h3>
            <p className="mt-2 max-w-[56ch] text-base leading-relaxed text-fg-muted">
              Choose what should work, and each student&apos;s lab is started and tested. The checks look at what the
              network does, not at which commands were typed. You see the result, write feedback and set the grade.
            </p>
            <Checks />
          </div>
          <div className="min-w-0">
            <h3 className="text-xl font-bold text-ink">Exams from your own question bank</h3>
            <p className="mt-2 max-w-[56ch] text-base leading-relaxed text-fg-muted">
              Timed exams, practice tests and quizzes with console exhibits, shuffled for each student. Results go
              to the gradebook. Try one of the starter questions:
            </p>
            <Question />
          </div>
        </div>
      </div>
    </section>
  );
}

function Checks() {
  const { moving } = useMotion();
  const ref = useRef<HTMLDivElement>(null);
  const seen = useInView(ref, { once: true, margin: "0px 0px -20% 0px" });
  const [ran, setRan] = useState(0);
  useEffect(() => {
    if (!seen || ran >= CHECKS.length) return;
    const timer = window.setTimeout(() => setRan(ran + 1), 750);
    return () => window.clearTimeout(timer);
  }, [seen, ran]);
  const done = moving ? ran : CHECKS.length;
  const score = CHECKS.slice(0, done).reduce((n, c) => n + (c.ok ? c.points : 0), 0);
  return (
    <div ref={ref} className="mt-6 border-2 border-ink">
      <div className="flex items-end justify-between gap-4 bg-cable px-5 py-4 text-ink">
        <p className="text-base font-bold">Example: branch office lab</p>
        <p className="land-display text-5xl leading-none tabular-nums">{score}<span className="text-2xl">/{TOTAL}</span></p>
      </div>
      <ul>
        {CHECKS.map((c, i) => (
          <li key={c.text} className={cn("land-check flex min-h-14 items-center gap-3 border-t-2 border-ink px-5 py-2", i < done && "is-done", i === done && seen && "is-running")}>
            <span className={cn("flex h-7 w-7 shrink-0 items-center justify-center rounded-full border-2",
              i >= done ? "border-line" : c.ok ? "border-ok bg-ok text-white" : "border-danger bg-danger text-white")}>
              {i < done && (c.ok ? <Check size={16} strokeWidth={3} aria-label="Passed" /> : <X size={16} strokeWidth={3} aria-label="Failed" />)}
            </span>
            <span className="min-w-0 flex-1 text-base text-ink">{c.text}</span>
            <span className="font-mono text-sm text-fg-muted">{i < done ? (c.ok ? c.points : 0) : "–"}/{c.points}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function Question() {
  const [chosen, setChosen] = useState<number | null>(null);
  const right = chosen === QUESTION.correct;
  return (
    <div className="mt-6 border-2 border-ink p-5">
      <p id="try-question" className="text-base font-semibold text-ink">{QUESTION.text}</p>
      <pre className="mt-3 overflow-x-auto rounded bg-terminal p-3 text-xs leading-5 text-screen-fg">{QUESTION.exhibit}</pre>
      <div role="group" aria-labelledby="try-question" className="mt-4 grid gap-2">
        {QUESTION.options.map((o, i) => {
          const show = chosen !== null && (i === QUESTION.correct || i === chosen);
          return (
            <button key={o} type="button" data-ripple aria-pressed={chosen === i} onClick={() => setChosen(i)}
              className={cn("flex min-h-11 items-center gap-3 rounded border-2 px-3 py-2 text-left font-mono text-sm transition-colors",
                !show && "border-line text-ink hover:border-ink",
                show && (i === QUESTION.correct ? "border-ok bg-ok text-white" : "border-danger text-danger"))}>
              <span className="font-bold">{"ABCD"[i]}</span> {o}
            </button>
          );
        })}
      </div>
      <p role="status" className="mt-4 min-h-[4.5rem] text-sm leading-relaxed text-fg-muted">
        {chosen === null ? "Pick an answer." : <><strong className="text-ink">{right ? "Right." : "Not that one."}</strong> {QUESTION.explanation}</>}
      </p>
    </div>
  );
}
