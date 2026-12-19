"use client";

/**
 * Choosing an exam's questions (managers): add them from the bank, order
 * them and set their points.  Every change is saved straight away.  Once a
 * student has started, the list can't change.
 */

import { useCallback, useEffect, useState } from "react";
import { ArrowDown, ArrowUp, ChevronDown, Download, Library, Lock, Plus, RefreshCw, Trash2 } from "lucide-react";
import { DialogFrame } from "@/components/courses/CourseDialogs";
import { Button } from "@/components/ui/Button";
import {
  DIFFICULTY_LABEL, downloadExamQuestions, getBlueprints, getExamQuestions, KIND_LABEL, listQuestions, listTopics, plainText, plural, setExamQuestions,
  type Blueprint, type Exam, type ExamQuestion, type Question, type QuestionFilters as Filters,
} from "@/lib/exams-api";
import { errorText } from "@/lib/users-api";
import { BankQuestion } from "./BankQuestion";
import { DownloadQuestions } from "./DownloadQuestions";
import { QuestionFilters } from "./QuestionFilters";

type Row = { question_id: string; points: number; latest?: boolean };
const asRow = ({ question_id, points }: ExamQuestion): Row => ({ question_id, points });

export function ExamQuestions({ exam, onChanged }: { exam: Exam; onChanged: () => void }) {
  const [questions, setQuestions] = useState<ExamQuestion[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [adding, setAdding] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [opened, setOpened] = useState<number | null>(null);
  const locked = Boolean(exam.counts && exam.counts.submitted + exam.counts.in_progress > 0);

  const load = useCallback(async () => {
    try {
      setQuestions(await getExamQuestions(exam.id));
      setError(null);
    } catch (err) {
      setError(errorText(err));
    }
  }, [exam.id]);
  useEffect(() => { void load(); }, [load]);

  async function save(rows: Row[]): Promise<boolean> {
    setBusy(true);
    setError(null);
    try {
      setQuestions(await setExamQuestions(exam.id, rows));
      onChanged();
      return true;
    } catch (err) {
      setError(errorText(err));
      return false;
    } finally {
      setBusy(false);
    }
  }

  if (!questions) {
    return error
      ? <p role="alert" className="py-8 text-center text-sm text-danger">{error} <button className="underline" onClick={() => void load()}>Retry</button></p>
      : <div className="h-40 animate-pulse rounded-xl bg-overlay" aria-busy="true" />;
  }

  const rows = questions.map(asRow);
  const points = questions.reduce((n, q) => n + q.points, 0);
  const outdated = questions.filter((q) => q.outdated).length;

  function move(index: number, by: number) {
    const next = [...rows];
    [next[index], next[index + by]] = [next[index + by], next[index]];
    void save(next);
  }

  return (
    <section className="rounded-xl border border-line bg-panel" aria-label="Exam questions">
      <div className="flex flex-wrap items-center gap-2 border-b border-line px-4 py-3">
        <p className="flex-1 text-sm font-semibold text-fg">
          {plural(questions.length, "question")}
          <span className="ml-2 text-xs font-normal text-fg-muted">
            {plural(points, "point")}
            {exam.draw_count ? ` · each student gets ${Math.min(exam.draw_count, questions.length)}` : ""}
          </span>
        </p>
        {questions.length > 0 && (
          <Button size="sm" variant="secondary" data-ripple onClick={() => setDownloading(true)}>
            <Download size={13} aria-hidden="true" /> Download
          </Button>
        )}
        {locked ? (
          <span className="inline-flex items-center gap-1.5 text-xs text-fg-muted">
            <Lock size={12} aria-hidden="true" /> Fixed: students have started
          </span>
        ) : (
          <>
            {outdated > 0 && (
              <Button size="sm" variant="secondary" data-ripple disabled={busy}
                onClick={() => void save(rows.map((r) => ({ ...r, latest: true })))}>
                <RefreshCw size={13} aria-hidden="true" /> Use newest versions ({outdated})
              </Button>
            )}
            <Button size="sm" data-ripple disabled={busy} onClick={() => setAdding(true)}>
              <Plus size={13} aria-hidden="true" /> Add questions
            </Button>
          </>
        )}
      </div>
      {error && <p role="alert" className="border-b border-line bg-danger/5 px-4 py-2 text-xs text-danger">{error}</p>}

      {questions.length === 0 ? (
        <div className="px-4 py-12 text-center">
          <Library size={22} className="mx-auto text-fg-subtle" aria-hidden="true" />
          <p className="mt-2 text-sm font-medium text-fg">No questions yet</p>
          <p className="mx-auto mt-1 max-w-sm text-xs text-fg-muted">
            Add published questions from your bank. The exam needs at least one before you can publish it.
          </p>
        </div>
      ) : (
        <ol className="divide-y divide-line">
          {questions.map((q, i) => {
            const open = opened === q.id;
            return (
              <li key={q.id}>
                <div className="flex flex-wrap items-start gap-x-3 gap-y-2 px-4 py-3">
                  <span className="w-5 pt-0.5 text-right text-xs tabular-nums text-fg-subtle">{i + 1}</span>
                  <button type="button" aria-expanded={open} onClick={() => setOpened(open ? null : q.id)}
                    className="group min-w-0 flex-1 basis-52 text-left">
                    <span className={"line-clamp-2 text-sm group-hover:text-accent " + (q.excluded ? "text-fg-subtle line-through" : "text-fg")}>{plainText(q.prompt)}</span>
                    <span className="mt-0.5 flex flex-wrap gap-x-2 text-[11px] text-fg-muted">
                      {q.topic && <span className="font-medium text-accent">{q.topic}</span>}
                      <span>{KIND_LABEL[q.kind]}</span>
                      <span>{DIFFICULTY_LABEL[q.difficulty]}</span>
                      {q.excluded && <span className="font-medium text-warn">Doesn&apos;t count</span>}
                      {q.outdated && !locked && <span className="font-medium text-warn">Newer version in the bank</span>}
                    </span>
                  </button>
                  <div className="ml-8 flex items-center gap-1 sm:ml-0">
                    <PointsInput value={q.points} disabled={locked || busy} label={`Points for question ${i + 1}`}
                      onCommit={(n) => void save(rows.map((r, at) => (at === i ? { ...r, points: n } : r)))} />
                    {!locked && (
                      <>
                        <SmallButton label={`Move question ${i + 1} up`} disabled={busy || i === 0} onClick={() => move(i, -1)}><ArrowUp size={13} /></SmallButton>
                        <SmallButton label={`Move question ${i + 1} down`} disabled={busy || i === rows.length - 1} onClick={() => move(i, 1)}><ArrowDown size={13} /></SmallButton>
                        <SmallButton label={`Remove question ${i + 1}`} disabled={busy} onClick={() => void save(rows.filter((_, at) => at !== i))}><Trash2 size={13} /></SmallButton>
                      </>
                    )}
                    <ChevronDown size={14} className={"hidden text-fg-subtle transition-transform sm:block " + (open ? "rotate-180" : "")} aria-hidden="true" />
                  </div>
                </div>
                {open && <div className="border-t border-line bg-surface px-4 py-4 sm:px-12"><BankQuestion question={q} /></div>}
              </li>
            );
          })}
        </ol>
      )}

      {downloading && (
        <DownloadQuestions count={questions.length} name={exam.title} onClose={() => setDownloading(false)}
          what={exam.draw_count && exam.draw_count < questions.length
            ? `Every question of ${exam.title}. Each student gets ${exam.draw_count} of them.` : `Every question of ${exam.title}, in its order.`}
          download={(format, answers) => downloadExamQuestions(exam.id, format, answers)} />
      )}
      {adding && (
        <QuestionPicker taken={new Set(rows.map((r) => r.question_id))} onClose={() => setAdding(false)}
          onAdd={async (ids) => {
            if (await save([...rows, ...ids.map((id) => ({ question_id: id, points: 1 }))])) setAdding(false);
          }} error={error} />
      )}
    </section>
  );
}

/** Saves when the field is left or Enter is pressed, not on every key. */
function PointsInput({ value, disabled, label, onCommit }: {
  value: number; disabled: boolean; label: string; onCommit: (points: number) => void;
}) {
  const [text, setText] = useState(String(value));
  useEffect(() => setText(String(value)), [value]);
  function commit() {
    const n = Math.min(100, Math.max(1, Math.round(Number(text) || value)));
    setText(String(n));
    if (n !== value) onCommit(n);
  }
  return (
    <label className="mr-1 flex items-center gap-1 text-[11px] text-fg-muted">
      <input type="number" min={1} max={100} value={text} disabled={disabled} aria-label={label}
        onChange={(e) => setText(e.target.value)} onBlur={commit} onKeyDown={(e) => { if (e.key === "Enter") commit(); }}
        className="w-14 rounded-md border border-line bg-panel px-2 py-1 text-right text-xs text-fg outline-none focus:border-accent disabled:bg-overlay" />
      pts
    </label>
  );
}

function SmallButton({ label, disabled, onClick, children }: {
  label: string; disabled: boolean; onClick: () => void; children: React.ReactNode;
}) {
  return (
    <button type="button" aria-label={label} title={label} data-ripple disabled={disabled} onClick={onClick}
      className="rounded-md p-1.5 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-30">
      {children}
    </button>
  );
}

function QuestionPicker({ taken, onAdd, onClose, error }: {
  taken: Set<string>; onAdd: (ids: string[]) => Promise<void>; onClose: () => void; error: string | null;
}) {
  const [filters, setFilters] = useState<Filters>({});
  const [data, setData] = useState<{ count: number; results: Question[] } | null>(null);
  const [blueprints, setBlueprints] = useState<Blueprint[]>([]);
  const [topics, setTopics] = useState<string[]>([]);
  const [chosen, setChosen] = useState<string[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    listQuestions({ ...filters, usable: "1", page_size: 200 })
      .then((d) => { if (current) { setData(d); setLoadError(null); } })
      .catch((err) => { if (current) setLoadError(errorText(err)); });
    return () => { current = false; };
  }, [filters]);
  useEffect(() => {
    getBlueprints().then(setBlueprints).catch(() => undefined);
    listTopics().then((t) => setTopics(t.map((x) => x.topic))).catch(() => undefined);
  }, []);

  const available = (data?.results ?? []).filter((q) => !taken.has(q.id));
  const unchosen = available.filter((q) => !chosen.includes(q.id));

  return (
    <DialogFrame title="Add questions" icon={Library} wide="xl" onClose={onClose}
      onSubmit={(e) => {
        e.preventDefault();
        if (!chosen.length) return;
        setBusy(true);
        void onAdd(chosen).finally(() => setBusy(false));
      }}
      submit={
        <button type="submit" disabled={busy || !chosen.length} data-ripple
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
          {busy ? "Adding…" : chosen.length ? `Add ${plural(chosen.length, "question")}` : "Add"}
        </button>
      }>
      <QuestionFilters filters={filters} onChange={setFilters} blueprints={blueprints} topics={topics} />
      <div className="flex items-center justify-between text-xs text-fg-muted" aria-live="polite">
        <span>{plural(available.length, "question")} to add{data && data.count > 200 ? " (first 200 shown; filter to see others)" : ""}</span>
        <button type="button" className="font-medium text-accent hover:underline disabled:opacity-50" disabled={!available.length}
          onClick={() => setChosen(unchosen.length
            ? [...chosen, ...unchosen.map((q) => q.id)]
            : chosen.filter((id) => !available.some((q) => q.id === id)))}>
          {unchosen.length || !available.length ? "Select all shown" : "Clear those shown"}
        </button>
      </div>
      <ul className="h-80 divide-y divide-line overflow-y-auto rounded-lg border border-line">
        {data === null && !loadError && <li className="h-full animate-pulse bg-overlay" aria-busy="true" />}
        {available.map((q) => (
          <li key={q.id}>
            <label className="flex cursor-pointer items-start gap-3 px-3 py-2.5 hover:bg-overlay">
              <input type="checkbox" className="mt-0.5" checked={chosen.includes(q.id)}
                onChange={() => setChosen((c) => (c.includes(q.id) ? c.filter((id) => id !== q.id) : [...c, q.id]))} />
              <span className="min-w-0 flex-1">
                <span className="line-clamp-2 text-[13px] text-fg">{plainText(q.prompt)}</span>
                <span className="mt-0.5 flex flex-wrap gap-x-2 text-[11px] text-fg-muted">
                  {q.topic && <span className="font-medium text-accent">{q.topic}</span>}
                  <span>{KIND_LABEL[q.kind]}</span>
                  <span>{DIFFICULTY_LABEL[q.difficulty]}</span>
                </span>
              </span>
            </label>
          </li>
        ))}
        {data && available.length === 0 && (
          <li className="px-4 py-12 text-center text-xs text-fg-muted">
            {data.count ? "Every question that matches is in the exam already."
              : "No published questions match. Write some in the question bank first."}
          </li>
        )}
      </ul>
      {(error || loadError) && <p role="alert" className="text-xs text-danger">{error ?? loadError}</p>}
    </DialogFrame>
  );
}
