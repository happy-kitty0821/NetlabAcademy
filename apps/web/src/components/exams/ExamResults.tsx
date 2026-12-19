"use client";

/**
 * How the class did (managers): the spread of scores, each topic, each
 * question with what students chose, and every student's attempts.
 *
 * A question that turns out to be wrong can stop counting, which scores
 * every attempt again.  A student can be given extra time, attempts or a
 * later closing.
 */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { CalendarClock, Check, ChevronDown, Download, RefreshCw, TimerReset } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { Button } from "@/components/ui/Button";
import { formatWhen, fromLocalInput, toLocalInput } from "@/lib/assignments-api";
import {
  attemptHref, captureHref, excludeQuestion, getResults, plainText, plural, removeAllowance, scoreTone, setAllowance, tookText,
  type Exam, type ExamResults as Results, type QuestionResult, type StudentResult, type TopicResult,
} from "@/lib/exams-api";
import { saveCsv } from "@/lib/gradebook-api";
import { errorText } from "@/lib/users-api";
import { DiagramView } from "./Diagram";
import { PacketCapture } from "./PacketCapture";
import { Exhibit } from "./QuestionView";

const STATE = {
  not_started: ["Not started", "border-line bg-overlay text-fg-muted"],
  in_progress: ["Taking it now", "border-accent/25 bg-accent-subtle text-accent"],
  submitted: ["Submitted", "border-ok/25 bg-ok/10 text-ok"],
  missing: ["Missed", "border-danger/25 bg-danger/10 text-danger"],
} as const;

export function ExamResults({ exam, onChanged }: { exam: Exam; onChanged: () => void }) {
  const [data, setData] = useState<Results | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [allowing, setAllowing] = useState<StudentResult | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setData(await getResults(exam.id));
      setError(null);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoading(false);
    }
  }, [exam.id]);
  useEffect(() => { void load(); }, [load]);

  if (!data) {
    return error
      ? <p role="alert" className="py-8 text-center text-sm text-danger">{error} <button className="underline" onClick={() => void load()}>Retry</button></p>
      : <div className="h-60 animate-pulse rounded-xl bg-overlay" aria-busy="true" />;
  }

  const s = data.summary;

  async function exclude(q: QuestionResult) {
    setError(null);
    try {
      await excludeQuestion(exam.id, q.id, !q.excluded);
      await load();
      onChanged();
    } catch (err) {
      setError(errorText(err));
    }
  }

  function exportCsv() {
    if (!data) return;
    saveCsv(`${exam.title}-results`, [
      ["Student", "Email", "Status", "Score (%)", ...(exam.graded ? [`Grade (/${exam.points})`] : []), "Attempts", "Submitted"],
      ...data.students.map((r) => [
        r.student.full_name || r.student.email, r.student.email, STATE[r.state][0], r.percent,
        ...(exam.graded ? [r.grade] : []), r.attempts.length,
        r.attempts.find((a) => a.id === r.counting_id)?.submitted_at ?? "",
      ]),
    ]);
  }

  const tiles: [string, string, string?][] = [
    ["Submitted", `${s.submitted} of ${s.students}`],
    ["Average", s.average === null ? "—" : `${s.average}%`, scoreTone(s.average).text],
    ["Median", s.median === null ? "—" : `${s.median}%`],
    s.passed === null
      ? ["Lowest to highest", s.lowest === null ? "—" : `${s.lowest}–${s.highest}%`]
      : [`Passed (${exam.pass_percent}% or more)`, `${s.passed} of ${s.submitted}`],
  ];

  return (
    <div className="space-y-5">
      <div className="flex items-center justify-end gap-2">
        <Button size="sm" variant="secondary" data-ripple disabled={loading} onClick={() => void load()}>
          <RefreshCw size={13} className={loading ? "animate-spin" : ""} aria-hidden="true" /> Refresh
        </Button>
        <Button size="sm" variant="secondary" data-ripple disabled={!data.students.length} onClick={exportCsv}>
          <Download size={13} aria-hidden="true" /> Export CSV
        </Button>
      </div>
      {error && <p role="alert" className="rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-sm text-danger">{error}</p>}

      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {tiles.map(([label, value, tone]) => (
          <div key={label} className="rounded-xl border border-line bg-panel px-4 py-3">
            <dt className="truncate text-[11px] font-semibold uppercase tracking-wide text-fg-muted">{label}</dt>
            <dd className={"mt-1 text-xl font-semibold tabular-nums " + (tone ?? "text-fg")}>{value}</dd>
          </div>
        ))}
      </dl>

      {s.submitted > 0 && (
        <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-2">
          <Panel title="Scores">
            <Spread buckets={s.buckets} />
          </Panel>
          <Panel title="Topics, weakest first">
            <Topics topics={data.topics} />
          </Panel>
          {data.domains.length > 0 && (
            <Panel title="Score by domain">
              <Topics topics={data.domains} />
            </Panel>
          )}
        </div>
      )}

      <Panel title="Students" flush>
        {data.students.length === 0 ? (
          <p className="px-4 py-8 text-center text-sm text-fg-muted">No students in this course yet.</p>
        ) : (
          <ul className="divide-y divide-line">
            {data.students.map((r) => <StudentRow key={r.student.id} exam={exam} row={r} onAllow={() => setAllowing(r)} />)}
          </ul>
        )}
      </Panel>

      {s.submitted > 0 && (
        <Panel title="Questions" flush>
          <ol className="divide-y divide-line">
            {data.questions.map((q) => <QuestionRow key={q.id} question={q} onExclude={() => void exclude(q)} />)}
          </ol>
        </Panel>
      )}

      {allowing && (
        <AllowanceDialog exam={exam} row={allowing} onClose={() => setAllowing(null)}
          onSaved={() => { setAllowing(null); void load(); }} />
      )}
    </div>
  );
}

function Panel({ title, flush, children }: { title: string; flush?: boolean; children: React.ReactNode }) {
  return (
    <section className="rounded-xl border border-line bg-panel" aria-label={title}>
      <h2 className="border-b border-line px-4 py-2.5 text-sm font-semibold text-fg">{title}</h2>
      <div className={flush ? "" : "p-4"}>{children}</div>
    </section>
  );
}

/** How many students scored in each band of ten percent. */
function Spread({ buckets }: { buckets: number[] }) {
  const most = Math.max(...buckets, 1);
  const label = (i: number) => (i === 9 ? "90–100%" : `${i * 10}–${i * 10 + 9}%`);
  return (
    <div>
      <ul className="flex h-32 items-end gap-0.5 border-b border-line" aria-label="Students by score">
        {buckets.map((n, i) => (
          <li key={i} tabIndex={0} aria-label={`${label(i)}: ${plural(n, "student")}`}
            className="group relative flex h-full flex-1 flex-col items-center justify-end outline-none">
            <span className="pointer-events-none absolute -top-1 z-10 hidden whitespace-nowrap rounded-md border border-line bg-panel px-2 py-1 text-[11px] text-fg shadow-md group-hover:block group-focus-visible:block">
              {label(i)}: {plural(n, "student")}
            </span>
            {n > 0 && <span className="mb-0.5 text-[11px] tabular-nums text-fg-muted">{n}</span>}
            <span className="w-full max-w-8 rounded-t bg-accent group-hover:bg-accent-strong" style={{ height: `${(n / most) * 80}%` }} />
          </li>
        ))}
      </ul>
      <div className="mt-1 flex justify-between text-[11px] tabular-nums text-fg-subtle" aria-hidden="true">
        <span>0%</span><span>50%</span><span>100%</span>
      </div>
    </div>
  );
}

/** Topic scores as bars: for the class here, for one student in their review. */
export function Topics({ topics }: { topics: TopicResult[] }) {
  if (!topics.length) return <p className="text-xs text-fg-muted">Nothing to show yet.</p>;
  return (
    <ul className="space-y-2.5">
      {topics.map((t) => (
        <li key={t.topic}>
          <div className="flex items-baseline justify-between gap-3 text-xs">
            <span className="truncate text-fg">{t.topic}</span>
            <span className="shrink-0 tabular-nums text-fg-muted">
              <b className={scoreTone(t.percent).text}>{t.percent}%</b> · {plural(t.questions, "answer")}
            </span>
          </div>
          <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-overlay">
            <div className={"h-full rounded-full " + scoreTone(t.percent).bar} style={{ width: `${t.percent}%` }} />
          </div>
        </li>
      ))}
    </ul>
  );
}

function StudentRow({ exam, row: r, onAllow }: { exam: Exam; row: StudentResult; onAllow: () => void }) {
  const [label, tone] = STATE[r.state];
  const name = r.student.full_name || r.student.email;
  const a = r.allowance;
  return (
    <li className="px-4 py-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <div className="min-w-0 flex-1 basis-40">
          <p className="truncate text-sm font-medium text-fg">{name}</p>
          <p className="truncate text-[11px] text-fg-muted">{r.student.email}</p>
        </div>
        {r.percent !== null && (
          <span className={`rounded-md px-2 py-0.5 text-sm font-semibold tabular-nums ${scoreTone(r.percent).bg} ${scoreTone(r.percent).text}`}>
            {r.percent}%{exam.graded && <span className="ml-1 text-[11px] font-normal">{r.grade}/{exam.points}</span>}
          </span>
        )}
        {(r.state !== "submitted" || r.percent === null) && (
          <span className={"rounded-full border px-2 py-0.5 text-[11px] font-medium " + tone}>{label}</span>
        )}
        <Button size="sm" variant="ghost" data-ripple onClick={onAllow} aria-label={`Extra time or attempts for ${name}`}>
          <TimerReset size={13} aria-hidden="true" /> {a ? "Allowance" : "Give more"}
        </Button>
      </div>
      {a && (
        <p className="mt-1 flex items-center gap-1 text-[11px] text-warn">
          <CalendarClock size={11} aria-hidden="true" />
          {[a.extra_minutes && `${a.extra_minutes} extra minutes`, a.extra_attempts && plural(a.extra_attempts, "extra attempt"),
            a.closes_at && `closes ${formatWhen(a.closes_at)}`].filter(Boolean).join(" · ")}
        </p>
      )}
      {r.attempts.length > 0 && (
        <ul className="mt-2 space-y-1">
          {r.attempts.map((t) => (
            <li key={t.id} className="flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-fg-muted">
              {t.status === "submitted" ? (
                <Link href={attemptHref(exam.course_id, exam.id, t.id)} className="font-medium text-accent hover:underline">
                  Attempt {t.number}: {t.grading ? "being graded" : `${t.percent}%`}
                </Link>
              ) : <span className="font-medium text-fg">Attempt {t.number}: started {formatWhen(t.started_at)}</span>}
              {t.id === r.counting_id && r.attempts.length > 1 && <span className="text-ok">counts</span>}
              {t.submitted_at && <span>{formatWhen(t.submitted_at)}, took {tookText(t)}</span>}
              {t.changed && <span className="text-warn">points changed by hand</span>}
              {t.timed_out && <span>time ran out</span>}
              {t.locked_out ? <span className="font-medium text-danger">submitted by the exam lock after {plural(t.warnings, "warning")}</span>
                : t.warnings > 0 && <span className="font-medium text-warn">{plural(t.warnings, "warning")}</span>}
              {t.times_left > 0 && <span title="How often the student switched to another tab or window">left the page {t.times_left}×</span>}
              {t.times_opened > 1 && <span title="Includes reloading the page">opened {t.times_opened}×</span>}
            </li>
          ))}
        </ul>
      )}
    </li>
  );
}

function QuestionRow({ question: q, onExclude }: { question: QuestionResult; onExclude: () => void }) {
  const [open, setOpen] = useState(false);
  return (
    <li>
      <button type="button" aria-expanded={open} onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center gap-3 px-4 py-3 text-left hover:bg-overlay/60">
        <span className="w-5 text-right text-xs tabular-nums text-fg-subtle">{q.position}</span>
        <span className="min-w-0 flex-1">
          <span className={(open ? "block whitespace-pre-wrap text-sm " : "line-clamp-2 text-sm ") + (q.excluded ? "text-fg-subtle line-through" : "text-fg")}>{plainText(q.prompt)}</span>
          <span className="text-[11px] text-fg-muted">
            {q.topic && <>{q.topic} · </>}
            {q.asked ? `${q.right} of ${q.asked} fully right` : "Not asked yet"}
            {q.skipped > 0 && ` · ${q.skipped} left blank`}
            {q.excluded && <b className="text-warn"> · doesn&apos;t count</b>}
          </span>
        </span>
        {q.percent !== null && (
          <span className={"text-sm font-semibold tabular-nums " + (q.excluded ? "text-fg-subtle" : scoreTone(q.percent).text)}>{q.percent}%</span>
        )}
        <ChevronDown size={14} className={"shrink-0 text-fg-subtle transition-transform " + (open ? "rotate-180" : "")} aria-hidden="true" />
      </button>
      {open && (
        <div className="space-y-3 border-t border-line bg-surface px-4 py-4 sm:px-12">
          <DiagramView diagram={q.diagram} />
          <PacketCapture from={q.capture && captureHref(q.capture.id)} />
          <Exhibit text={q.exhibit} />
          {q.parts.length > 0 ? <Parts question={q} /> : <ul className="space-y-2">
            {q.options.map((o) => {
              const n = q.picks[o.id ?? ""] ?? 0;
              const share = q.asked ? Math.round((100 * n) / q.asked) : 0;
              return (
                <li key={o.id}>
                  <div className="flex items-baseline gap-2 text-xs">
                    <span className="min-w-0 flex-1 break-words text-fg">
                      {o.correct && <Check size={12} className="mr-1 inline text-ok" aria-label="Correct" />}{o.text}
                    </span>
                    <span className="shrink-0 tabular-nums text-fg-muted">{n} ({share}%)</span>
                  </div>
                  <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-overlay">
                    <div className={"h-full rounded-full " + (o.correct ? "bg-ok" : "bg-fg-subtle")} style={{ width: `${share}%` }} />
                  </div>
                </li>
              );
            })}
          </ul>}
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" variant="secondary" data-ripple onClick={onExclude}>
              {q.excluded ? "Count this question again" : "Stop counting this question"}
            </Button>
            <span className="text-[11px] text-fg-muted">Every attempt is scored again straight away.</span>
          </div>
        </div>
      )}
    </li>
  );
}

/** Drag and drop, typed answers and labs (by check): how many had each part right, and what the others gave. */
function Parts({ question: q }: { question: QuestionResult }) {
  return (
    <ul className="space-y-2.5">
      {q.parts.map((p, i) => {
        const share = q.asked ? Math.round((100 * p.right) / q.asked) : 0;
        return (
          <li key={i}>
            <div className="flex items-baseline gap-2 text-xs">
              <span className="min-w-0 flex-1 break-words text-fg">
                {p.text || "Answer"}
                {p.correct !== "" && <span className="text-fg-muted"> → {p.correct ?? "not used"}</span>}
              </span>
              <span className="shrink-0 tabular-nums text-fg-muted">{p.right} right ({share}%)</span>
            </div>
            <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-overlay">
              <div className="h-full rounded-full bg-ok" style={{ width: `${share}%` }} />
            </div>
            {p.mistakes.length > 0 && (
              <p className="mt-1 break-words text-[11px] text-fg-muted">
                Others gave: {p.mistakes.map((m) => `${m.text} (${m.count})`).join(", ")}
              </p>
            )}
          </li>
        );
      })}
    </ul>
  );
}

function AllowanceDialog({ exam, row, onSaved, onClose }: {
  exam: Exam; row: StudentResult; onSaved: () => void; onClose: () => void;
}) {
  const [minutes, setMinutes] = useState(String(row.allowance?.extra_minutes || ""));
  const [attempts, setAttempts] = useState(String(row.allowance?.extra_attempts || ""));
  const [closes, setCloses] = useState(toLocalInput(row.allowance?.closes_at ?? null));
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(action: () => Promise<unknown>) {
    setBusy(true);
    setError(null);
    try {
      await action();
      onSaved();
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  }
  const button = "rounded-md border px-3 py-1.5 text-xs font-semibold disabled:opacity-60 ";

  return (
    <DialogFrame title={`More for ${row.student.full_name || row.student.email}`} icon={TimerReset} wide onClose={onClose}
      onSubmit={(e) => {
        e.preventDefault();
        void run(() => setAllowance(exam.id, row.student.id, {
          extra_minutes: Number(minutes) || 0, extra_attempts: Number(attempts) || 0, closes_at: fromLocalInput(closes),
        }));
      }}
      submit={
        <>
          {row.allowance && (
            <button type="button" disabled={busy} data-ripple className={button + "border-line text-danger hover:bg-overlay"}
              onClick={() => void run(() => removeAllowance(exam.id, row.student.id))}>
              Remove
            </button>
          )}
          <button type="submit" disabled={busy} data-ripple className={button + "border-accent bg-accent text-white"}>
            {busy ? "Saving…" : "Save"}
          </button>
        </>
      }>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Extra minutes</span>
          <input type="number" min={0} max={600} value={minutes} placeholder="0" className={FIELD + " disabled:bg-overlay"}
            disabled={exam.time_limit === null} onChange={(e) => setMinutes(e.target.value)} />
          {exam.time_limit === null && <span className="text-[11px] text-fg-muted">This exam has no time limit.</span>}
        </label>
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Extra attempts</span>
          <input type="number" min={0} max={100} value={attempts} placeholder="0" className={FIELD + " disabled:bg-overlay"}
            disabled={exam.max_attempts === null} onChange={(e) => setAttempts(e.target.value)} />
          {exam.max_attempts === null && <span className="text-[11px] text-fg-muted">Attempts aren&apos;t limited.</span>}
        </label>
      </div>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Closes for this student</span>
        <input type="datetime-local" value={closes} className={FIELD + " disabled:bg-overlay"} disabled={!exam.closes_at}
          onChange={(e) => setCloses(e.target.value)} />
        <span className="text-[11px] text-fg-muted">
          {exam.closes_at ? "Leave empty to keep the exam's own closing time." : "This exam doesn't close."}
        </span>
      </label>
      <p className="text-[11px] text-fg-muted">More time also applies to an attempt already under way. The student is notified.</p>
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </DialogFrame>
  );
}
