"use client";

/**
 * /courses/<id>/exams/<exam>/attempts/<attempt> — taking an exam, and the
 * review once it is submitted.
 *
 * Answers are saved one after another as they are chosen.  If a save fails
 * because the connection dropped, it is tried again until it works, and the
 * page says so.  The clock counts down from what the server said; at zero
 * the page asks the server again (the instructor may have given more time)
 * before it submits.
 *
 * Submitting goes through a list of every question, so a blank or flagged
 * one is seen in time.
 *
 * In a one-way exam the server only ever sends the question the student is
 * at; going on to the next one is final.
 *
 * A lab question is answered in the lab workspace, which saves it and comes
 * back here (``?question=<n>``, the question it was opened from).
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  Check, ChevronLeft, ChevronRight, CloudOff, FileQuestion, Flag, ListChecks, LoaderCircle, Network, PencilLine, RotateCcw, Send,
  ShieldAlert,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { formatDue, formatWhen } from "@/lib/assignments-api";
import {
  attemptCaptureHref, checkItem, examHref, examLabHref, getAttempt, nextItem, openExamLab, plural, saveItem, scoreTone, submitAttempt, tookText,
  type Attempt, type AttemptItem, type Violation,
} from "@/lib/exams-api";
import { deleteSimulation, examRunningKey, loadRunningSession, storeRunningSession } from "@/lib/simulation-api";
import { useStoredFlag } from "@/lib/use-stored-flag";
import { errorText } from "@/lib/users-api";
import { Countdown } from "./Countdown";
import { Topics } from "./ExamResults";
import { ChangeHistory, ChangeNote, PointsDialog } from "./GradeChanges";
import { hasLocks, LockChip, WarningDialog } from "./ExamLockNotice";
import { LabCard, LabChecks } from "./LabCard";
import { AnswerCheck, QuestionMap } from "./QuestionMap";
import { pickOption, QuestionView } from "./QuestionView";
import { useExamLock } from "./useExamLock";

const RETRY_MS = 2500;
const GRADING_MS = 3000;

/** The server answered and said no, as opposed to not being reachable. */
function refused(err: unknown): boolean {
  const code = (err as { error?: { code?: string } })?.error?.code;
  return code === "validation_error" || code === "not_found" || code === "permission_denied";
}

export function ExamAttempt() {
  const { courseId, examId, attemptId } = useParams<{ courseId: string; examId: string; attemptId: string }>();
  const [attempt, setAttempt] = useState<Attempt | null>(null);
  const [error, setError] = useState<string | null>(null);
  const asked = useRef<string | null>(null);
  // The question whose lab the student comes back from.
  const [from, setFrom] = useState(0);

  const load = useCallback((fromLab = false) => {
    getAttempt(attemptId, fromLab).then((a) => { setAttempt(a); setError(null); }).catch((err) => setError(errorText(err)));
  }, [attemptId]);

  useEffect(() => {
    // Once per attempt: opening it is counted.
    if (asked.current === attemptId) return;
    asked.current = attemptId;
    const question = Number(new URLSearchParams(window.location.search).get("question")) || 0;
    setFrom(question);
    if (question) window.history.replaceState(null, "", window.location.pathname);
    load(question > 0);
  }, [attemptId, load]);

  // The checks on a lab are still running: the score comes when they're done.
  const grading = Boolean(attempt?.grading);
  useEffect(() => {
    if (!grading) return;
    const timer = setInterval(load, GRADING_MS);
    return () => clearInterval(timer);
  }, [grading, load]);

  if (!attempt) {
    return error ? (
      <div className="mx-auto flex max-w-md flex-col items-center gap-3 py-16 text-center">
        <FileQuestion size={22} className="text-fg-subtle" aria-hidden="true" />
        <p role="alert" className="text-sm text-fg">{error}</p>
        <div className="flex gap-4 text-xs text-accent">
          <button className="hover:underline" onClick={() => load()}>Try again</button>
          <Link href={examHref(courseId, examId)} className="hover:underline">Back to the exam</Link>
        </div>
      </div>
    ) : <div className="mx-auto h-80 max-w-5xl animate-pulse rounded-xl bg-overlay" aria-busy="true" />;
  }
  return attempt.status === "in_progress"
    ? <Runner attempt={attempt} startAt={from} onAttempt={setAttempt} />
    : <Review attempt={attempt} onAttempt={setAttempt} />;
}

// ── Taking it ────────────────────────────────────────────────────────────────

type Change = { answer?: string[]; flagged?: boolean };

function Runner({ attempt, startAt, onAttempt }: {
  attempt: Attempt;
  /** The question to show first; 0 for the first one without an answer. */
  startAt: number;
  onAttempt: (attempt: Attempt) => void;
}) {
  const confirm = useConfirm();
  const router = useRouter();
  const [items, setItems] = useState(attempt.items);
  const [current, setCurrent] = useState(() => {
    const back = attempt.items.findIndex((i) => i.position === startAt);
    return Math.max(0, back >= 0 ? back : attempt.items.findIndex((i) => !i.answer.length));
  });
  const [opening, setOpening] = useState(false);
  const [saving, setSaving] = useState<"saved" | "saving" | "offline">("saved");
  const [submitting, setSubmitting] = useState(false);
  const [checking, setChecking] = useState(false);
  const [moving, setMoving] = useState(false);
  const oneWay = attempt.exam.one_way;
  const total = attempt.question_count;
  const [error, setError] = useState<string | null>(null);
  // Looking over every answer, before submitting.
  const [looking, setLooking] = useState(false);
  const [keys, setKeys] = useStoredFlag("netlab_exam_keys", true);
  const questionRef = useRef<HTMLDivElement>(null);

  // ── Saving: what still has to reach the server, newest change per question.
  const pending = useRef(new Map<number, Change>());
  const worker = useRef<Promise<void> | null>(null);
  const gone = useRef(false);
  useEffect(() => {
    gone.current = false;
    return () => { gone.current = true; };
  }, []);

  const refresh = useCallback(async () => {
    const fresh = await getAttempt(attempt.id);
    setItems(fresh.items);
    onAttempt(fresh);
    return fresh;
  }, [attempt.id, onAttempt]);

  /** Send everything pending, in order; resolves once it has all arrived. */
  const flush = useCallback((): Promise<void> => {
    worker.current ??= (async () => {
      while (pending.current.size && !gone.current) {
        const [position, change] = pending.current.entries().next().value as [number, Change];
        pending.current.delete(position);
        setSaving((s) => (s === "offline" ? s : "saving"));
        try {
          await saveItem(attempt.id, position, change);
          setSaving(pending.current.size ? "saving" : "saved");
        } catch (err) {
          if (refused(err)) {
            // Finished in the meantime, or changed in another tab: show what the server has.
            pending.current.clear();
            setSaving("saved");
            setError(errorText(err));
            await refresh().catch(() => undefined);
            break;
          }
          // A newer change to the same question wins over the one that failed.
          pending.current.set(position, { ...change, ...pending.current.get(position) });
          setSaving("offline");
          await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
        }
      }
    })().finally(() => { worker.current = null; });
    return worker.current;
  }, [attempt.id, refresh]);

  function change(position: number, next: Change) {
    setError(null);
    setItems((all) => all.map((i) => (i.position === position ? { ...i, ...next } : i)));
    pending.current.set(position, { ...pending.current.get(position), ...next });
    void flush();
  }

  // Warn before leaving only if something hasn't been saved.
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (pending.current.size || worker.current) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  // ── Handing in
  const submit = useCallback(async () => {
    setSubmitting(true);
    setError(null);
    try {
      await flush();
      onAttempt(await submitAttempt(attempt.id));
    } catch (err) {
      setError(errorText(err));
      setSubmitting(false);
    }
  }, [attempt.id, flush, onAttempt]);

  /** The time ran out, or the server handed it in: show what it has. */
  const ended = useCallback(async (why: string) => {
    setSubmitting(true);
    for (;;) {
      if (gone.current) return;
      try {
        // Don't let a save that keeps failing hold this up.
        await Promise.race([flush(), new Promise((resolve) => setTimeout(resolve, 2000))]);
        const fresh = await getAttempt(attempt.id);
        if (fresh.status === "in_progress" && (fresh.seconds_left === null || fresh.seconds_left > 2)) {
          onAttempt(fresh);          // the instructor gave more time
          setSubmitting(false);
          return;
        }
        onAttempt(fresh.status === "submitted" ? fresh : await submitAttempt(attempt.id));
        return;
      } catch (err) {
        setError(`${why} ${errorText(err)} Trying again…`);
        await new Promise((resolve) => setTimeout(resolve, RETRY_MS));
      }
    }
  }, [attempt.id, flush, onAttempt]);

  const lock = useExamLock({
    attemptId: attempt.id, locks: attempt.exam, warnings: attempt.warnings, active: attempt.is_mine && !submitting,
    save: flush, onSubmitted: () => void ended("Your exam was submitted."),
  });

  /** One-way exams: leave this question for good. */
  async function advance() {
    const last = attempt.position >= total;
    const short = item.answer.length < item.choose;
    if (short || last) {
      const ok = await confirm({
        title: last ? "Finish the exam?" : item.answer.length ? "Go on with this answer?" : "Go on without an answer?",
        message: (short ? "This question isn't fully answered, and you can't come back to it." : "This was the last question.")
          + (last ? " You can't change anything after you finish." : ""),
        confirmLabel: last ? "Finish" : "Next question",
        cancelLabel: "Stay here",
        tone: short ? "warning" : "accent",
        from: { label: `Question ${attempt.position}`, icon: FileQuestion },
        to: last ? { label: "Submitted", icon: Send } : { label: `Question ${attempt.position + 1}`, icon: ChevronRight },
      });
      if (!ok) return;
    }
    setMoving(true);
    setError(null);
    try {
      await flush();
      const fresh = await nextItem(attempt.id, item.position, item.answer);
      setItems(fresh.items);
      onAttempt(fresh);
      if (fresh.status === "in_progress") go(0);
    } catch (err) {
      setError(errorText(err));
      // Time ran out, or it moved on in another tab.
      if (refused(err)) await refresh().catch(() => undefined);
    } finally {
      setMoving(false);
    }
  }

  async function askSubmit() {
    if (oneWay) {
      const ok = await confirm({
        title: "End the exam now?",
        message: "You can't come back to it. Questions you haven't reached count as not answered.",
        confirmLabel: "End exam",
        cancelLabel: "Keep working",
        tone: "warning",
        from: { label: "Answers", icon: FileQuestion },
        to: { label: "Submitted", icon: Send },
        details: [{ label: "Not reached yet", value: total - attempt.position }],
      });
      if (ok) await submit();
      return;
    }
    const blank = items.filter((i) => !i.answer.length).length;
    const short = items.filter((i) => i.answer.length && i.answer.length < i.choose).length;
    const flagged = items.filter((i) => i.flagged).length;
    const ok = await confirm({
      title: "Submit the exam?",
      message: blank || short
        ? "Some questions aren't fully answered. You can't change anything after you submit."
        : "Every question is answered. You can't change anything after you submit.",
      confirmLabel: "Submit",
      cancelLabel: "Keep working",
      tone: blank || short ? "warning" : "accent",
      from: { label: "Answers", icon: FileQuestion },
      to: { label: "Submitted", icon: Send },
      details: [
        { label: "Answered", value: `${items.length - blank} of ${items.length}` },
        ...(short ? [{ label: "Missing a choice", value: short }] : []),
        ...(flagged ? [{ label: "Flagged", value: flagged }] : []),
      ],
    });
    if (ok) await submit();
  }

  async function openLab() {
    setOpening(true);
    setError(null);
    try {
      await flush();
      // Once the answer is checked the lab can only be looked at.
      if (!item.checked) await openExamLab(attempt.id, item.position);
      lock.allowLeaving();
      router.push(examLabHref(attempt.id, item.position));
    } catch (err) {
      setError(errorText(err));
      setOpening(false);
      if (refused(err)) await refresh().catch(() => undefined);
    }
  }

  async function startOver() {
    const ok = await confirm({
      title: "Start this lab over?",
      message: "Everything you did in it is thrown away, and you get the original lab again. The clock isn't reset.",
      confirmLabel: "Start over",
      cancelLabel: "Keep my work",
      tone: "danger",
      from: { label: "Your lab", icon: Network },
      to: { label: "Original lab", icon: RotateCcw },
    });
    if (!ok) return;
    setOpening(true);
    setError(null);
    try {
      // Left running (by the browser's Back button), the old lab would be found and saved again.
      const key = examRunningKey(attempt.id, item.position);
      const left = loadRunningSession(key);
      storeRunningSession(key, null);
      if (left) await deleteSimulation(left).catch(() => undefined);
      const lab = await openExamLab(attempt.id, item.position, true);
      setItems((all) => all.map((i) => (i.position === item.position ? { ...i, lab: { opened: true, saved_at: lab.saved_at } } : i)));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setOpening(false);
    }
  }

  async function check() {
    setChecking(true);
    setError(null);
    try {
      await flush();
      const result = await checkItem(attempt.id, item.position);
      setItems((all) => all.map((i) => (i.position === result.position ? result : i)));
    } catch (err) {
      setError(errorText(err));
    } finally {
      setChecking(false);
    }
  }

  function look() {
    setLooking(true);
    requestAnimationFrame(() => {
      document.getElementById("main-content")?.scrollTo({ top: 0 });
      document.getElementById("answer-check-title")?.focus({ preventScroll: true });
    });
  }

  function go(index: number) {
    setLooking(false);
    setCurrent(index);
    // Screen readers start at the new question; everyone sees its top.
    requestAnimationFrame(() => {
      questionRef.current?.focus({ preventScroll: true });
      questionRef.current?.scrollIntoView({ block: "nearest" });
    });
  }

  const item = items[current];
  const answered = items.filter((i) => i.answer.length).length;
  const locked = submitting || checking || moving || item.checked;

  // 1 to 9 pick an option, N and P turn the page, F flags.
  useEffect(() => {
    if (!keys || oneWay || looking) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.ctrlKey || e.metaKey || e.altKey || e.repeat || submitting) return;
      if (e.target instanceof Element && e.target.closest("textarea, select, [contenteditable=true], input:not([type=radio]):not([type=checkbox])")) return;
      if (document.querySelector("[role=dialog], [role=alertdialog]")) return;
      const key = e.key.toLowerCase();
      const option = ["single", "multiple", "true_false"].includes(item.kind) && !locked ? item.options[Number(key) - 1] : undefined;
      if (option) change(item.position, { answer: pickOption(item.kind, item.choose, item.answer, option.id) });
      else if (key === "n" && current < items.length - 1) go(current + 1);
      else if (key === "p" && current > 0) go(current - 1);
      else if (key === "f") change(item.position, { flagged: !item.flagged });
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  const saved = saving === "offline" ? (
    <span className="inline-flex items-center gap-1 font-medium text-danger"><CloudOff size={11} aria-hidden="true" /> Not saved, trying again</span>
  ) : saving === "saving" ? (
    <span className="inline-flex items-center gap-1"><LoaderCircle size={11} className="animate-spin" aria-hidden="true" /> Saving</span>
  ) : <span className="inline-flex items-center gap-1 text-ok"><Check size={11} aria-hidden="true" /> Saved</span>;
  const finish = oneWay ? (
    <Button size="sm" variant="secondary" data-ripple loading={submitting} className="w-full" onClick={() => void askSubmit()}>
      <Send size={13} aria-hidden="true" /> End exam
    </Button>
  ) : !looking && (
    <Button size="sm" data-ripple loading={submitting} className="w-full" onClick={look}>
      <ListChecks size={13} aria-hidden="true" /> Review and submit
    </Button>
  );

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <header className="sticky -top-6 z-20 space-y-2 rounded-xl border border-line bg-panel px-4 py-3 shadow-sm">
        <div className="flex items-center gap-3">
          <div className="min-w-0 flex-1">
            <h1 className="truncate text-sm font-semibold text-fg">{attempt.exam.title}</h1>
            <p className="flex flex-wrap items-center gap-x-2 text-[11px] text-fg-muted" aria-live="polite">
              <span className="tabular-nums">{oneWay ? `Question ${attempt.position} of ${total}` : `${answered} of ${items.length} answered`}</span>
              {saved}
            </p>
          </div>
          <div className="hidden sm:block"><LockChip locks={attempt.exam} count={lock.count} /></div>
          {attempt.seconds_left !== null && <Countdown key={`${attempt.deadline} ${attempt.seconds_left}`} seconds={attempt.seconds_left} onEnd={() => void ended("The time is up.")} />}
          {finish && <div className="hidden shrink-0 sm:block">{finish}</div>}
        </div>
        {(finish || hasLocks(attempt.exam)) && (
          <div className="flex items-center gap-2 sm:hidden">
            <LockChip locks={attempt.exam} count={lock.count} />
            {finish && <div className="flex-1">{finish}</div>}
          </div>
        )}
        <div className="h-1 w-full overflow-hidden rounded-full bg-overlay" aria-hidden="true">
          <div className="h-full rounded-full bg-accent transition-[width]" style={{ width: `${oneWay ? (100 * (attempt.position - 1)) / total : (100 * answered) / items.length}%` }} />
        </div>
      </header>

      {error && <p role="alert" className="rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-sm text-danger">{error}</p>}
      {lock.warning && <WarningDialog what={lock.warning} count={lock.count} limit={attempt.exam.lock_limit} onClose={lock.dismiss} />}

      <div data-exam-question className={attempt.exam.lock_copy ? NO_SELECT : undefined}>
      {looking ? (
        <AnswerCheck items={items} submitting={submitting} onGo={go} onBack={() => go(current)} onSubmit={() => void askSubmit()} />
      ) : (
      <div className={"grid grid-cols-1 items-start gap-4 " + (oneWay ? "" : "lg:grid-cols-[minmax(0,1fr)_16rem]")}>
        <section className="rounded-xl border border-line bg-panel">
          <div ref={questionRef} tabIndex={-1} className="scroll-mt-28 p-5 outline-none!" aria-label={`Question ${oneWay ? attempt.position : current + 1} of ${total}`}>
            <div className="mb-4 flex items-center gap-3">
              <h2 className="flex-1 text-xs font-semibold uppercase tracking-wide text-fg-muted">
                Question {oneWay ? attempt.position : current + 1} of {total}
                <span className="ml-2 font-normal normal-case tracking-normal">{plural(item.points, "point")}</span>
              </h2>
              {!oneWay && <button type="button" aria-pressed={item.flagged} data-ripple disabled={submitting}
                onClick={() => change(item.position, { flagged: !item.flagged })}
                className={"inline-flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs font-medium " +
                  (item.flagged ? "border-warn/40 bg-warn/10 text-warn" : "border-line text-fg-muted hover:bg-overlay")}>
                <Flag size={12} aria-hidden="true" /> {item.flagged ? "Flagged" : "Flag"}
              </button>}
            </div>
            <QuestionView key={item.position} kind={item.kind} prompt={item.prompt} exhibit={item.exhibit} options={item.options}
              diagram={item.diagram} capture={attemptCaptureHref(attempt.id, item)} aiRequest={item.ai_request} notes={item.result?.notes}
              choose={item.choose} targets={item.targets} many={item.many} fields={item.fields} answer={item.answer}
              correct={item.result?.correct} right={item.result?.right} explanation={item.result?.explanation}
              disabled={locked}
              onChange={item.checked ? undefined : (answer) => change(item.position, { answer })}>
              {item.lab && (
                <LabCard opened={item.lab.opened} savedAt={item.lab.saved_at} done={item.checked} busy={opening}
                  disabled={submitting || checking || moving} onOpen={() => void openLab()} onStartOver={() => void startOver()} />
              )}
              {item.result && <LabChecks checks={item.result.checks} error={item.result.lab_error} />}
            </QuestionView>
            {item.result && <Verdict item={item} />}
          </div>
          <div className="sticky -bottom-6 z-10 flex items-center gap-2 rounded-b-xl border-t border-line bg-panel px-5 py-3">
            {!oneWay && <Button size="sm" variant="secondary" data-ripple disabled={current === 0} onClick={() => go(current - 1)}>
              <ChevronLeft size={13} aria-hidden="true" /> Previous
            </Button>}
            {item.answer.length > 0 && !item.checked && !item.lab && (
              <Button size="sm" variant="ghost" disabled={submitting} onClick={() => change(item.position, { answer: [] })}>Clear</Button>
            )}
            <span className="flex-1" />
            {attempt.exam.feedback === "each" && !item.checked && (
              <Button size="sm" variant="secondary" data-ripple loading={checking} disabled={item.answer.length < item.choose} onClick={() => void check()}>
                {item.lab ? "Check my lab" : "Check answer"}
              </Button>
            )}
            {oneWay ? (
              <Button size="sm" data-ripple loading={moving} disabled={submitting} onClick={() => void advance()}>
                {attempt.position < total ? <>Next <ChevronRight size={13} aria-hidden="true" /></> : "Finish"}
              </Button>
            ) : current < items.length - 1 ? (
              <Button size="sm" data-ripple onClick={() => go(current + 1)}>Next <ChevronRight size={13} aria-hidden="true" /></Button>
            ) : (
              <Button size="sm" data-ripple loading={submitting} onClick={look}>Review and submit</Button>
            )}
          </div>
        </section>
        {!oneWay && (
          // On a phone "Review and submit" has the same list, always within reach.
          <div className="hidden lg:sticky lg:top-20 lg:block">
            <QuestionMap items={items} current={current} onGo={go}>
              <label className="mt-3 flex items-start gap-2 border-t border-line pt-3 text-[11px] text-fg-muted">
                <input type="checkbox" className="mt-0.5" checked={keys} onChange={(e) => setKeys(e.target.checked)} />
                <span>
                  Keyboard keys
                  <span className="mt-1 block leading-relaxed">
                    <kbd className={KBD}>1</kbd>–<kbd className={KBD}>9</kbd> choose, <kbd className={KBD}>N</kbd> next,{" "}
                    <kbd className={KBD}>P</kbd> previous, <kbd className={KBD}>F</kbd> flag
                  </span>
                </span>
              </label>
            </QuestionMap>
          </div>
        )}
      </div>
      )}
      </div>
    </div>
  );
}

/** The questions can't be selected or printed; what the student types can be. */
const NO_SELECT = "select-none print:hidden [&_input]:select-text [&_textarea]:select-text";
const KBD = "rounded border border-line bg-surface px-1 text-[10px] text-fg";

function Verdict({ item }: { item: AttemptItem }) {
  const credit = item.result?.credit ?? 0;
  const [text, tone] = credit === 1 ? ["Right", "text-ok"] : credit > 0 ? ["Partly right", "text-warn"] : ["Not right", "text-danger"];
  return <p role="status" className={"mt-3 text-sm font-semibold " + tone}>{text}</p>;
}

// ── Review ───────────────────────────────────────────────────────────────────

const WARNED: Record<Violation, string> = {
  left: "Left the exam", copy: "Tried to copy a question", paste: "Tried to paste text",
};

/** Instructors: the warnings given during the attempt. */
function WarningLog({ log }: { log: Attempt["warning_log"] }) {
  return (
    <details className="rounded-xl border border-line bg-panel">
      <summary className="cursor-pointer px-4 py-2.5 text-sm font-semibold text-fg">{plural(log.length, "warning")} from the exam lock</summary>
      <ol className="divide-y divide-line border-t border-line text-xs">
        {log.map((w, n) => (
          <li key={n} className="flex gap-3 px-4 py-2">
            <span className="w-5 text-right tabular-nums text-fg-subtle">{n + 1}</span>
            <span className="flex-1 text-fg">{WARNED[w.what]}</span>
            <span className="tabular-nums text-fg-muted">
              {new Date(w.at).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit", second: "2-digit" })}
            </span>
          </li>
        ))}
      </ol>
    </details>
  );
}

type Show = "all" | "wrong" | "flagged";
const TOPICS_SHOWN = 6;

function Review({ attempt, onAttempt }: { attempt: Attempt; onAttempt: (attempt: Attempt) => void }) {
  const { exam, items } = attempt;
  const router = useRouter();
  const [show, setShow] = useState<Show>("all");
  const [allTopics, setAllTopics] = useState(false);
  // Instructors: the question whose points are being changed.
  const [changing, setChanging] = useState<AttemptItem | null>(null);
  const tone = scoreTone(attempt.percent);
  const groups = useMemo(() => ({
    all: items,
    wrong: items.filter((i) => (i.result?.credit ?? 0) < 1),
    flagged: items.filter((i) => i.flagged),
  }), [items]);
  const back = examHref(exam.course_id, exam.id);

  function jump(index: number) {
    const item = items[index];
    if (!groups[show].includes(item)) setShow("all");
    requestAnimationFrame(() => {
      const card = document.getElementById(`question-${item.position}`);
      card?.focus({ preventScroll: true });
      card?.scrollIntoView({ block: "start" });
    });
  }
  // After handing in, the page may still be scrolled down to the last question.
  const topRef = useRef<HTMLDivElement>(null);
  useEffect(() => { topRef.current?.scrollIntoView({ block: "start" }); }, []);

  return (
    <div ref={topRef} className="mx-auto max-w-6xl scroll-mt-6 space-y-5">
      <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1 text-xs text-fg-muted">
        <Link href={`/courses/${exam.course_id}`} className="truncate hover:text-fg">{exam.course_name}</Link>
        <ChevronRight size={12} className="shrink-0 text-fg-subtle" aria-hidden="true" />
        <Link href={back} className="truncate hover:text-fg">{exam.title}</Link>
        <ChevronRight size={12} className="shrink-0 text-fg-subtle" aria-hidden="true" />
        <span className="shrink-0 text-fg" aria-current="page">Attempt {attempt.number}</span>
      </nav>

      <section className="flex flex-col gap-4 rounded-xl border border-line bg-panel p-5 sm:flex-row sm:items-center">
        <div className={"flex size-24 shrink-0 flex-col items-center justify-center rounded-2xl " + tone.bg}>
          {attempt.grading ? <LoaderCircle size={26} className="animate-spin text-fg-muted" aria-hidden="true" />
            : <span className={"text-2xl font-semibold tabular-nums " + tone.text}>{attempt.percent}%</span>}
          {attempt.passed !== null && <span className={"text-xs font-medium " + tone.text}>{attempt.passed ? "Passed" : "Not passed"}</span>}
        </div>
        <div className="min-w-0 flex-1">
          <h1 className="text-lg font-semibold text-fg">
            {attempt.is_mine ? exam.title : `${attempt.student.full_name || attempt.student.email}: ${exam.title}`}
          </h1>
          <p className="text-sm text-fg-muted" aria-live="polite">
            {attempt.grading ? "Checking the labs. The score appears here in a moment."
              : `${attempt.earned} of ${plural(attempt.possible ?? 0, "point")}`}
            {!attempt.grading && exam.pass_percent ? `, ${exam.pass_percent}% needed to pass` : ""}
          </p>
          <p className="mt-1 text-xs text-fg-muted">
            Submitted {formatWhen(attempt.submitted_at)} · took {tookText(attempt)}{attempt.timed_out && " · the time ran out"}
            {!attempt.locked_out && attempt.warnings > 0 && ` · ${plural(attempt.warnings, "warning")} from the exam lock`}
          </p>
        </div>
        <Link href={back} data-ripple className="self-start rounded-md border border-line px-3 py-1.5 text-xs font-medium text-fg hover:bg-overlay sm:self-center">
          Back to the exam
        </Link>
      </section>

      {attempt.locked_out && (
        <p className="flex items-start gap-2.5 rounded-lg border border-danger/30 bg-danger/5 px-4 py-3 text-sm text-fg">
          <ShieldAlert size={16} className="mt-0.5 shrink-0 text-danger" aria-hidden="true" />
          <span>
            <b className="font-semibold">Submitted by the exam lock.</b> The exam was handed in at warning {attempt.warnings}, with the answers saved by then.
            {attempt.is_mine && " If you think this was a mistake, talk to your instructor."}
          </span>
        </p>
      )}
      {attempt.warning_log.length > 0 && <WarningLog log={attempt.warning_log} />}

      {!attempt.released && (
        <p className="rounded-lg border border-line bg-panel px-4 py-3 text-sm text-fg-muted">
          {exam.feedback === "close"
            ? `You'll be able to review the questions and answers here once the exam has closed for everyone${exam.closes_at ? ` (${formatDue(exam.closes_at)} at the earliest)` : ""}.`
            : "Your instructor has chosen not to show the questions and answers for this exam."}
        </p>
      )}

      <div className={"grid grid-cols-1 items-start gap-5 " + (attempt.domains.length && attempt.topics.length ? "md:grid-cols-2" : "")}>
      {attempt.domains.length > 0 && (
        <section className="rounded-xl border border-line bg-panel p-4" aria-labelledby="domains-title">
          <h2 id="domains-title" className="mb-3 text-sm font-semibold text-fg">Score by domain</h2>
          <Topics topics={attempt.domains} />
        </section>
      )}

      {attempt.topics.length > 0 && (
        <section className="rounded-xl border border-line bg-panel p-4" aria-labelledby="topics-title">
          <h2 id="topics-title" className="mb-3 text-sm font-semibold text-fg">Topics, weakest first</h2>
          <Topics topics={allTopics ? attempt.topics : attempt.topics.slice(0, TOPICS_SHOWN)} />
          {attempt.topics.length > TOPICS_SHOWN && (
            <button type="button" aria-expanded={allTopics} onClick={() => setAllTopics(!allTopics)} className="mt-3 text-xs font-medium text-accent hover:underline">
              {allTopics ? "Show only the weakest" : `Show all ${attempt.topics.length} topics`}
            </button>
          )}
        </section>
      )}
      </div>

      <ChangeHistory changes={attempt.changes} />

      {attempt.released && (
        <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_16rem]">
          <div className="lg:sticky lg:top-0 lg:order-last"><QuestionMap items={items} onGo={jump} /></div>
          <div className="min-w-0 space-y-4">
          <div role="group" aria-label="Which questions" className="inline-flex rounded-lg border border-line bg-overlay p-0.5">
            {([["all", "All"], ["wrong", "To review"], ["flagged", "Flagged"]] as const).map(([id, label]) => (
              <button key={id} type="button" aria-pressed={show === id} onClick={() => setShow(id)}
                className={"rounded-md px-2.5 py-1 text-xs font-medium " + (show === id ? "bg-panel text-fg shadow-sm" : "text-fg-muted hover:text-fg")}>
                {label} <span className="tabular-nums text-fg-subtle">{groups[id].length}</span>
              </button>
            ))}
          </div>
          {groups[show].length === 0 && (
            <p className="rounded-xl border border-dashed border-line py-10 text-center text-sm text-fg-muted">
              {show === "wrong" ? "Nothing to review: every answer was right." : "No flagged questions."}
            </p>
          )}
          <ol className="space-y-4">
            {groups[show].map((i) => {
              const credit = i.result?.credit ?? 0;
              const [label, color] = i.result && i.result.credit === null ? ["Being checked", "border-line bg-overlay text-fg-muted"]
                : i.result?.excluded ? ["Doesn't count", "border-line bg-overlay text-fg-muted"]
                : credit === 1 ? ["Right", "border-ok/25 bg-ok/10 text-ok"]
                : credit > 0 ? ["Partly right", "border-warn/25 bg-warn/10 text-warn"]
                : i.answer.length ? ["Wrong", "border-danger/25 bg-danger/10 text-danger"]
                : ["Not answered", "border-danger/25 bg-danger/10 text-danger"];
              return (
                <li key={i.position} id={`question-${i.position}`} tabIndex={-1} className="scroll-mt-4 rounded-xl border border-line bg-panel p-5 outline-none!">
                  <div className="mb-3 flex flex-wrap items-center gap-2 text-[11px] text-fg-muted">
                    <span className="font-semibold uppercase tracking-wide">Question {i.position}</span>
                    <span className={"rounded-full border px-2 py-0.5 font-medium " + color}>{label}</span>
                    {!i.result?.excluded && <span className="tabular-nums">{i.result?.credit === null ? "–" : Math.round(credit * i.points * 100) / 100}/{i.points}</span>}
                    <span className="rounded bg-accent-subtle px-1.5 py-px font-medium text-accent">{i.result?.topic}</span>
                    {i.flagged && <Flag size={11} className="fill-warn text-warn" aria-label="Flagged" />}
                    {attempt.can_grade && !attempt.grading && !i.result?.excluded && (
                      <button type="button" data-ripple onClick={() => setChanging(i)} aria-label={`Change the points of question ${i.position}`}
                        className="ml-auto inline-flex items-center gap-1 rounded-md border border-line px-2 py-1 font-medium text-fg hover:bg-overlay">
                        <PencilLine size={11} aria-hidden="true" /> Change points
                      </button>
                    )}
                  </div>
                  <QuestionView kind={i.kind} prompt={i.prompt} exhibit={i.exhibit} options={i.options} choose={i.choose}
                    diagram={i.diagram} capture={attemptCaptureHref(attempt.id, i)} aiRequest={i.ai_request} notes={i.result?.notes}
                    targets={i.targets} many={i.many} fields={i.fields} right={i.result?.right}
                    answer={i.answer} correct={i.result?.correct} explanation={i.result?.explanation}>
                    {i.lab && (
                      <LabCard done opened={i.lab.opened} savedAt={i.lab.saved_at}
                        onOpen={() => router.push(examLabHref(attempt.id, i.position))} />
                    )}
                    {i.result && i.result.credit !== null && <LabChecks checks={i.result.checks} error={i.result.lab_error} />}
                  </QuestionView>
                  <ChangeNote change={i.result?.change} />
                </li>
              );
            })}
          </ol>
          </div>
        </div>
      )}
      {changing && (
        <PointsDialog attempt={attempt} item={changing} onClose={() => setChanging(null)}
          onSaved={(changed) => { setChanging(null); onAttempt(changed); }} />
      )}
    </div>
  );
}
