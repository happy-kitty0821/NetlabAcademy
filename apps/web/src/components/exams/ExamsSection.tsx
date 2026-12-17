"use client";

/**
 * The exams list on a course page: managers see every exam with how many
 * students have submitted, students the published ones with their result.
 */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ChevronRight, FileQuestion, Plus } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { dueRelative, formatDue } from "@/lib/assignments-api";
import type { Course } from "@/lib/courses-api";
import { examHref, listExams, minutesText, plural, scoreTone, type Exam } from "@/lib/exams-api";
import { errorText } from "@/lib/users-api";
import { ExamFormDialog } from "./ExamFormDialog";

export function ExamsSection({ course }: { course: Course }) {
  const router = useRouter();
  const [exams, setExams] = useState<Exam[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const manager = course.can_manage;

  const load = useCallback(async () => {
    setError(null);
    try {
      setExams(await listExams(course.id));
    } catch (err) {
      setError(errorText(err));
    }
  }, [course.id]);

  useEffect(() => { void load(); }, [load]);

  return (
    <section className="space-y-3 rounded-xl border border-line bg-panel p-4" aria-labelledby="exams-title">
      <div className="flex items-center gap-2">
        <FileQuestion size={14} className="text-accent" aria-hidden="true" />
        <h2 id="exams-title" className="flex-1 text-sm font-semibold text-fg">
          Exams
          {exams && exams.length > 0 && <span className="ml-1.5 font-normal text-fg-muted">{exams.length}</span>}
        </h2>
        {manager && course.status === "active" && (
          <Button size="sm" data-ripple onClick={() => setCreating(true)}>
            <Plus size={13} aria-hidden="true" /> New exam
          </Button>
        )}
      </div>

      {error ? (
        <p role="alert" className="py-6 text-center text-sm text-danger">
          {error} <button className="underline" onClick={() => void load()}>Retry</button>
        </p>
      ) : exams === null ? (
        <div className="h-14 animate-pulse rounded-lg bg-overlay" aria-busy="true" />
      ) : exams.length === 0 ? (
        <div className="rounded-lg border border-dashed border-line px-4 py-8 text-center">
          <p className="text-sm font-medium text-fg">No exams yet</p>
          <p className="mx-auto mt-1 max-w-sm text-xs text-fg-muted">
            {manager
              ? "Set a multiple-choice exam or a practice test from your question bank. It grades itself."
              : "Exams and practice tests your instructor sets will appear here."}
          </p>
        </div>
      ) : (
        <ul className="divide-y divide-line">
          {exams.map((e) => (
            <li key={e.id}>
              <Link href={examHref(course.id, e.id)} className="group -mx-2 flex items-center gap-3 rounded-lg px-2 py-2.5 hover:bg-overlay">
                <span aria-hidden="true" className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-accent-subtle text-accent">
                  <FileQuestion size={16} />
                </span>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-sm font-medium text-fg group-hover:text-accent">{e.title}</span>
                    {e.status === "draft" && (
                      <span className="shrink-0 rounded border border-warn/30 bg-warn/10 px-1.5 text-[10px] font-semibold uppercase tracking-wide text-warn">
                        Draft
                      </span>
                    )}
                  </div>
                  <p className="mt-0.5 text-[11px] text-fg-muted">{examFacts(e).join(" · ")}</p>
                </div>
                {manager ? <Progress exam={e} /> : <ExamState exam={e} />}
                <ChevronRight size={14} className="shrink-0 text-fg-subtle" aria-hidden="true" />
              </Link>
            </li>
          ))}
        </ul>
      )}

      {creating && (
        <ExamFormDialog courseId={course.id} onClose={() => setCreating(false)}
          onSaved={(e) => router.push(examHref(course.id, e.id))} />
      )}
    </section>
  );
}

/** "20 questions · 30 min · closes in 2 days · 100 pts" */
function examFacts(e: Exam): string[] {
  const limit = e.mine ? e.mine.time_limit : e.time_limit;
  const closes = e.mine ? e.mine.closes_at : e.closes_at;
  const now = Date.now();
  const facts = [plural(e.question_count, "question")];
  if (limit) facts.push(minutesText(limit));
  if (e.opens_at && Date.parse(e.opens_at) > now) facts.push(`opens ${formatDue(e.opens_at)}`);
  else if (closes) facts.push(`${Date.parse(closes) > now ? "closes" : "closed"} ${dueRelative(closes)}`);
  facts.push(e.graded ? `${e.points} pts` : "practice");
  return facts;
}

function Progress({ exam }: { exam: Exam }) {
  const c = exam.counts;
  if (!c || exam.status === "draft") {
    return <span className="hidden text-[11px] text-fg-subtle sm:block">Not visible to students</span>;
  }
  return (
    <div className="hidden w-36 shrink-0 sm:block">
      <div className="flex justify-between text-[11px] text-fg-muted">
        <span>{c.submitted}/{c.students} done</span>
        {c.average !== null && <span className={"font-semibold tabular-nums " + scoreTone(c.average).text}>avg {c.average}%</span>}
      </div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-overlay">
        <div className="h-full rounded-full bg-ok" style={{ width: `${c.students ? (100 * c.submitted) / c.students : 0}%` }} />
      </div>
    </div>
  );
}

/** Where the student stands: their score, or what they can do. */
export function ExamState({ exam }: { exam: Exam }) {
  const mine = exam.mine;
  if (!mine) return null;
  const chip = "shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium ";
  if (mine.open_attempt_id) return <span className={chip + "border-accent/25 bg-accent-subtle text-accent"}>In progress</span>;
  if (mine.percent !== null) {
    const tone = scoreTone(mine.percent);
    return <span className={`shrink-0 rounded-md px-2 py-0.5 text-xs font-semibold tabular-nums ${tone.bg} ${tone.text}`}>{mine.percent}%</span>;
  }
  if (mine.attempts.some((a) => a.grading)) return <span className={chip + "border-line bg-overlay text-fg-muted"}>Being graded</span>;
  if (mine.state === "upcoming") return <span className={chip + "border-line bg-overlay text-fg-muted"}>Not open yet</span>;
  if (mine.state === "closed") return <span className={chip + "border-danger/25 bg-danger/10 text-danger"}>Missed</span>;
  return <span className={chip + "border-ok/25 bg-ok/10 text-ok"}>Open</span>;
}
