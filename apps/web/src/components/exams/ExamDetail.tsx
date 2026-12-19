"use client";

/**
 * /courses/<id>/exams/<exam> — one exam.
 *
 * Managers choose its questions, change its settings, publish it and read
 * the results.  Students see the rules, start or carry on, and find their
 * past attempts.
 */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  Award, CheckCircle2, ChevronRight, CircleAlert, ClipboardCheck, Clock, Copy, Eye, EyeOff, FileQuestion, Pencil, Play, RotateCcw, Save, Send,
  SlidersHorizontal, Target, Trash2, Users, type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { CantOpen, CopyLinkButton } from "@/components/courses/ShareLink";
import { Markdown } from "@/components/ui/Markdown";
import { formatDue, formatWhen } from "@/lib/assignments-api";
import {
  attemptHref, deleteExam, duplicateExam, examHref, FEEDBACK_LABEL, getExam, minutesText, plural, scoreTone, startExam,
  tookText, updateExam, type Exam, type MyExam,
} from "@/lib/exams-api";
import { errorText } from "@/lib/users-api";
import { ExamFormDialog } from "./ExamFormDialog";
import { ExamQuestions } from "./ExamQuestions";
import { ExamResults } from "./ExamResults";

export function ExamDetail() {
  const { courseId, examId } = useParams<{ courseId: string; examId: string }>();
  const [exam, setExam] = useState<Exam | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);

  const load = useCallback(async () => {
    try {
      setExam(await getExam(examId));
      setError(null);
    } catch (err) {
      if ((err as { error?: { code?: string } })?.error?.code === "not_found") setMissing(true);
      else setError(errorText(err));
    }
  }, [examId]);
  useEffect(() => { void load(); }, [load]);

  if (missing) return <CantOpen what="exam" />;
  if (!exam) {
    return error ? (
      <div className="mx-auto flex max-w-md flex-col items-center gap-3 py-16 text-center">
        <FileQuestion size={22} className="text-fg-subtle" aria-hidden="true" />
        <p role="alert" className="text-sm text-fg">{error}</p>
        <Link href={`/courses/${courseId}`} className="text-xs text-accent hover:underline">Back to the course</Link>
      </div>
    ) : (
      <div className="mx-auto max-w-[100rem] space-y-4" aria-busy="true">
        <div className="h-28 animate-pulse rounded-xl bg-overlay" />
        <div className={LAYOUT}>
          <div className="h-72 animate-pulse rounded-xl bg-overlay" />
          <div className="h-56 animate-pulse rounded-xl bg-overlay" />
        </div>
      </div>
    );
  }

  return (
    <div className="mx-auto max-w-[100rem] space-y-5">
      <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1 text-xs text-fg-muted">
        <Link href="/courses" className="hover:text-fg">Courses</Link>
        <ChevronRight size={12} className="shrink-0 text-fg-subtle" aria-hidden="true" />
        <Link href={`/courses/${courseId}`} className="truncate hover:text-fg">{exam.course_name}</Link>
        <ChevronRight size={12} className="shrink-0 text-fg-subtle" aria-hidden="true" />
        <span className="truncate text-fg" aria-current="page">{exam.title}</span>
      </nav>
      {exam.can_manage
        ? <ManagerView exam={exam} onExam={setExam} reload={load} />
        : exam.mine && <StudentView exam={exam} mine={exam.mine} reload={load} />}
    </div>
  );
}

/** The page's two columns: the work on the left, a summary rail on the right. */
const LAYOUT = "grid grid-cols-1 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_19rem] 2xl:grid-cols-[minmax(0,1fr)_21rem]";
const CARD = "rounded-xl border border-line bg-panel";

/** A card of label / value rows for the rail. */
function RailFacts({ title, icon: Icon, action, facts }: {
  title: string; icon: typeof Users; action?: React.ReactNode; facts: [string, React.ReactNode][];
}) {
  const id = "rail-" + title.toLowerCase().replace(/\W+/g, "-");
  return (
    <section className={CARD} aria-labelledby={id}>
      <div className="flex items-center gap-2 border-b border-line px-4 py-2.5">
        <Icon size={14} className="text-accent" aria-hidden="true" />
        <h2 id={id} className="flex-1 text-sm font-semibold text-fg">{title}</h2>
        {action}
      </div>
      <dl className="divide-y divide-line">
        {facts.map(([label, value]) => (
          <div key={label} className="flex items-baseline justify-between gap-3 px-4 py-2">
            <dt className="shrink-0 text-xs text-fg-muted">{label}</dt>
            <dd className="min-w-0 text-right text-xs font-medium text-fg">{value}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

// ── Managers ─────────────────────────────────────────────────────────────────

function ManagerView({ exam, onExam, reload }: { exam: Exam; onExam: (exam: Exam) => void; reload: () => Promise<void> }) {
  const router = useRouter();
  const confirm = useConfirm();
  const counts = exam.counts;
  const taken = Boolean(counts && counts.submitted + counts.in_progress > 0);
  const [tab, setTab] = useState<"questions" | "results">(taken ? "results" : "questions");
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const draft = exam.status === "draft";

  async function run(action: () => Promise<void>) {
    setBusy(true);
    setError(null);
    try {
      await action();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function publish() {
    const ok = await confirm({
      title: `Publish ${exam.title}?`,
      message: "Every student in the course is notified. They can start it once it opens.",
      confirmLabel: "Publish",
      tone: "accent",
      from: { label: "Draft", icon: FileQuestion },
      to: { label: "Students", icon: Send },
      details: [
        { label: "Questions", value: exam.question_count },
        { label: "Time limit", value: exam.time_limit ? minutesText(exam.time_limit) : "none" },
        { label: "Opens", value: exam.opens_at ? formatDue(exam.opens_at) : "now" },
        { label: "Closes", value: exam.closes_at ? formatDue(exam.closes_at) : "never" },
      ],
    });
    if (ok) await run(async () => onExam(await updateExam(exam.id, { status: "published" })));
  }

  async function remove() {
    const ok = await confirm({
      title: `Delete ${exam.title}?`,
      message: taken
        ? "Every student's attempts and scores are deleted with it, and it leaves the gradebook. This can't be undone."
        : "The exam is deleted for good. Its questions stay in your bank.",
      confirmLabel: "Delete exam",
      tone: "danger",
      from: { label: "Exam", icon: FileQuestion },
      to: { label: "Deleted", icon: Trash2 },
      details: taken ? [{ label: "Students who took it", value: counts?.submitted ?? 0 }] : undefined,
    });
    if (ok) await run(async () => { await deleteExam(exam.id); router.push(`/courses/${exam.course_id}`); });
  }

  return (
    <>
      <section className={CARD + " overflow-hidden"}>
        <div className={"h-1 " + (draft ? "bg-warn" : "bg-accent")} aria-hidden="true" />
        <div className="flex flex-col gap-4 p-5 sm:flex-row sm:items-start">
          <span className="hidden size-12 shrink-0 items-center justify-center rounded-xl bg-accent-subtle text-accent sm:inline-flex">
            <FileQuestion size={22} aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1">
            <span className={"inline-block rounded-md px-2 py-0.5 text-xs font-medium " +
              (draft ? "bg-warn/10 text-warn" : "bg-ok/10 text-ok")}>
              {draft ? "Draft: students can't see it" : "Published"}
            </span>
            <h1 className="mt-1.5 text-xl font-semibold text-fg sm:text-2xl">{exam.title}</h1>
            <p className="mt-1 text-xs text-fg-muted">
              {plural(exam.question_count, "question")} each
              {exam.time_limit ? ` · ${minutesText(exam.time_limit)}` : " · no time limit"}
              {exam.graded ? ` · ${plural(exam.points, "point")}` : " · practice"}
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            {draft && (
              <Button size="sm" data-ripple disabled={busy || !exam.bank_count} onClick={() => void publish()}
                title={exam.bank_count ? undefined : "Add a question first"}>
                <Send size={13} aria-hidden="true" /> Publish
              </Button>
            )}
            {!draft && !taken && (
              <Button size="sm" variant="secondary" data-ripple disabled={busy}
                onClick={() => void run(async () => onExam(await updateExam(exam.id, { status: "draft" })))}>
                <EyeOff size={13} aria-hidden="true" /> Back to draft
              </Button>
            )}
            {!draft && <CopyLinkButton path={examHref(exam.course_id, exam.id)} />}
            <Button size="sm" variant="secondary" data-ripple disabled={busy} onClick={() => setEditing(true)}>
              <Pencil size={13} aria-hidden="true" /> Settings
            </Button>
            <Button size="sm" variant="secondary" data-ripple disabled={busy} aria-label="Make a copy" title="Make a copy"
              onClick={() => void run(async () => {
                const copy = await duplicateExam(exam.id);
                router.push(examHref(copy.course_id, copy.id));
              })}>
              <Copy size={13} aria-hidden="true" />
            </Button>
            <Button size="sm" variant="secondary" data-ripple disabled={busy} onClick={() => void remove()}
              aria-label="Delete exam" title="Delete exam" className="text-danger">
              <Trash2 size={13} aria-hidden="true" />
            </Button>
          </div>
        </div>
      </section>
      {error && <p role="alert" className="rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-sm text-danger">{error}</p>}

      <div className={LAYOUT}>
      <div className="min-w-0 space-y-4">
      <div role="tablist" aria-label="Exam sections" className="flex gap-1 border-b border-line"
        onKeyDown={(e) => {
          if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
          const next = tab === "questions" ? "results" : "questions";
          setTab(next);
          document.getElementById(`exam-tab-${next}`)?.focus();
        }}>
        {([["questions", "Questions", exam.bank_count], ["results", "Results", counts?.submitted]] as const).map(([id, label, n]) => {
          const on = tab === id;
          return (
            <button key={id} id={`exam-tab-${id}`} type="button" role="tab" aria-selected={on} aria-controls={`exam-panel-${id}`}
              tabIndex={on ? 0 : -1} data-ripple onClick={() => setTab(id)}
              className={"relative flex items-center gap-1.5 px-3 py-2.5 text-sm transition-colors " + (on ? "font-semibold text-fg" : "text-fg-muted hover:text-fg")}>
              {label}
              <span className={"rounded-full px-1.5 py-px text-[11px] font-medium tabular-nums " + (on ? "bg-accent-subtle text-accent" : "bg-overlay text-fg-muted")}>{n ?? 0}</span>
              {on && <span className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-accent" aria-hidden="true" />}
            </button>
          );
        })}
      </div>
      <div id={`exam-panel-${tab}`} role="tabpanel" aria-labelledby={`exam-tab-${tab}`}>
        {tab === "questions"
          ? <ExamQuestions exam={exam} onChanged={() => void reload()} />
          : <ExamResults exam={exam} onChanged={() => void reload()} />}
      </div>
      </div>

      <aside className="space-y-5 lg:sticky lg:top-4" aria-label="Exam summary">
        {!draft && counts && <ClassCard counts={counts} />}
        <RailFacts title="Settings" icon={SlidersHorizontal} facts={[
          ["Opens", exam.opens_at ? formatDue(exam.opens_at) : "When published"],
          ["Closes", exam.closes_at ? formatDue(exam.closes_at) : "Never"],
          ["Time limit", exam.time_limit ? minutesText(exam.time_limit) : "None"],
          ["Attempts", exam.max_attempts ? `${exam.max_attempts}${exam.max_attempts > 1 ? `, ${exam.score_policy} counts` : ""}` : `No limit, ${exam.score_policy} counts`],
          ["Questions each", exam.question_count],
          ...(exam.blueprint ? [["Mix", "By domain weight"] as [string, string]] : []),
          ["Going back", exam.one_way ? "Not allowed" : "Allowed"],
          ["Answers shown", FEEDBACK_LABEL[exam.feedback]],
          ["Gradebook", exam.graded ? plural(exam.points, "point") : "Practice, not graded"],
          ["Pass mark", exam.pass_percent ? `${exam.pass_percent}%` : "None"],
        ]} action={
          <button type="button" data-ripple disabled={busy} onClick={() => setEditing(true)}
            className="rounded-md px-1.5 py-0.5 text-xs font-medium text-accent hover:bg-accent-subtle disabled:opacity-50">
            Change
          </button>
        } />
      </aside>
      </div>

      {editing && (
        <ExamFormDialog courseId={exam.course_id} exam={exam} onClose={() => setEditing(false)}
          onSaved={(e) => { onExam(e); setEditing(false); }} />
      )}
    </>
  );
}

/** How far the class has got: submitted, taking it now, not started. */
function ClassCard({ counts }: { counts: NonNullable<Exam["counts"]> }) {
  const { students, submitted, in_progress: taking, average } = counts;
  const waiting = Math.max(0, students - submitted - taking);
  const pct = (n: number) => (students ? (n / students) * 100 : 0);
  return (
    <section className={CARD + " p-4"} aria-labelledby="class-card-title">
      <div className="flex items-center gap-2">
        <Users size={14} className="text-accent" aria-hidden="true" />
        <h2 id="class-card-title" className="flex-1 text-sm font-semibold text-fg">Class</h2>
        {average !== null && (
          <span className={"text-xs font-semibold tabular-nums " + scoreTone(average).text}>avg {average}%</span>
        )}
      </div>
      <p className="mt-2 text-2xl font-semibold tabular-nums text-fg">
        {submitted}<span className="text-sm font-normal text-fg-muted"> of {students} submitted</span>
      </p>
      <div className="mt-2 flex h-2 gap-0.5 overflow-hidden rounded-full bg-overlay" aria-hidden="true">
        {submitted > 0 && <span className="bg-ok" style={{ width: `${pct(submitted)}%` }} />}
        {taking > 0 && <span className="bg-accent" style={{ width: `${pct(taking)}%` }} />}
      </div>
      <ul className="mt-3 space-y-1 text-xs text-fg-muted">
        {([["bg-ok", "Submitted", submitted], ["bg-accent", "Taking it now", taking], ["bg-line", "Not started", waiting]] as const)
          .map(([dot, label, n]) => (
            <li key={label} className="flex items-center gap-2">
              <span className={"size-2 rounded-full " + dot} aria-hidden="true" />
              <span className="flex-1">{label}</span>
              <span className="font-medium tabular-nums text-fg">{n}</span>
            </li>
          ))}
      </ul>
    </section>
  );
}

// ── Students ─────────────────────────────────────────────────────────────────

const WHEN_ANSWERS: Record<Exam["feedback"], string> = {
  each: "You can check each answer as you go. Once checked, it can't change.",
  submit: "You'll see the correct answers as soon as you submit.",
  close: "You'll see your score when you submit, and the correct answers once the exam has closed for everyone.",
  score: "You'll see your score and how you did on each topic, but not the correct answers.",
};

function Fact({ icon: Icon, label, value }: { icon: LucideIcon; label: string; value: React.ReactNode }) {
  return (
    <div className="flex items-center gap-2.5 bg-panel px-4 py-3 sm:px-5">
      <Icon size={16} className="shrink-0 text-accent" aria-hidden="true" />
      <div className="flex min-w-0 flex-col-reverse">
        <dt className="text-[11px] text-fg-muted">{label}</dt>
        <dd className="text-sm font-semibold tabular-nums text-fg">{value}</dd>
      </div>
    </div>
  );
}

function StudentView({ exam, mine, reload }: { exam: Exam; mine: MyExam; reload: () => Promise<void> }) {
  const router = useRouter();
  const confirm = useConfirm();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Turns into "open" (or "closed") by itself while the page is showing.
  useEffect(() => {
    const next = mine.state === "upcoming" ? exam.opens_at : mine.state === "open" ? mine.closes_at : null;
    if (!next) return;
    const wait = Date.parse(next) - Date.now() + 1000;
    if (wait <= 0 || wait > 86_400_000) return;
    const timer = setTimeout(() => void reload(), wait);
    return () => clearTimeout(timer);
  }, [exam.opens_at, mine.closes_at, mine.state, reload]);

  async function start() {
    if (!mine.open_attempt_id && (mine.time_limit || mine.max_attempts)) {
      const ok = await confirm({
        title: `Start ${exam.title}?`,
        message: mine.time_limit
          ? "The clock starts now and keeps running even if you close the page."
          : "Your answers are saved as you go, so you can close the page and come back.",
        confirmLabel: "Start",
        tone: "accent",
        from: { label: "You", icon: Play },
        to: { label: "Exam", icon: FileQuestion },
        details: [
          { label: "Questions", value: exam.question_count },
          ...(exam.one_way ? [{ label: "Going back", value: "Not allowed" }] : []),
          ...(mine.time_limit ? [{ label: "Time", value: minutesText(mine.time_limit) }] : []),
          ...(mine.attempts_left !== null ? [{ label: "Attempts left", value: mine.attempts_left }] : []),
        ],
      });
      if (!ok) return;
    }
    setBusy(true);
    setError(null);
    try {
      const { id } = await startExam(exam.id);
      router.push(attemptHref(exam.course_id, exam.id, id));
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
      void reload();
    }
  }

  const rules: [LucideIcon, string][] = [
    ...(exam.one_way ? [] : [[Save, "Your answers are saved as you choose them. You can change them until you submit."] as [LucideIcon, string]]),
    ...(mine.time_limit ? [[Clock, "When the time runs out, the exam is submitted with the answers you have saved."] as [LucideIcon, string]] : []),
    [ClipboardCheck, WHEN_ANSWERS[exam.feedback]],
    ...(mine.max_attempts !== 1 ? [[Award, `Your ${exam.score_policy} attempt counts.`] as [LucideIcon, string]] : []),
    [Eye, "Your instructor can see how often you open the exam and switch away from its page."],
  ];
  const tone = scoreTone(mine.percent);
  const why = mine.open_attempt_id || mine.can_start ? null
    : mine.state === "upcoming" ? `Opens ${formatDue(exam.opens_at)}.`
    : mine.state === "closed" ? "This exam has closed."
    : "You have used all your attempts.";

  return (
    <>
      <section className={CARD + " overflow-hidden"}>
        <div className="h-1 bg-accent" aria-hidden="true" />
        <div className="flex items-start gap-4 p-5">
          <span className="hidden size-12 shrink-0 items-center justify-center rounded-xl bg-accent-subtle text-accent sm:inline-flex">
            <FileQuestion size={22} aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
              {exam.graded ? `Exam · ${plural(exam.points, "point")}` : "Practice · not graded"}
            </p>
            <h1 className="text-xl font-semibold text-fg sm:text-2xl">{exam.title}</h1>
            <p className="mt-1 text-xs text-fg-muted">
              {mine.state === "upcoming" && exam.opens_at ? `Opens ${formatDue(exam.opens_at)}` : mine.closes_at ? `Closes ${formatDue(mine.closes_at)}` : "No closing date"}
            </p>
          </div>
        </div>
        <dl className="grid grid-cols-2 gap-px border-t border-line bg-line sm:grid-cols-4">
          <Fact icon={FileQuestion} label="Questions" value={exam.question_count} />
          <Fact icon={Clock} label="Time limit" value={mine.time_limit ? minutesText(mine.time_limit) : "None"} />
          <Fact icon={RotateCcw} label="Attempts left" value={mine.attempts_left === null ? "No limit" : `${mine.attempts_left} of ${mine.max_attempts}`} />
          <Fact icon={Target} label="To pass" value={exam.pass_percent ? `${exam.pass_percent}%` : "No pass mark"} />
        </dl>
      </section>
      {error && <p role="alert" className="rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-sm text-danger">{error}</p>}

      <div className={LAYOUT}>
      <aside className="space-y-5 lg:sticky lg:top-4 lg:order-last" aria-label="Your exam">
        <section className={CARD + " space-y-3 p-4"} aria-labelledby="your-exam-title">
          <h2 id="your-exam-title" className="text-sm font-semibold text-fg">Your exam</h2>
          {mine.percent !== null && (
            <div className={"rounded-lg px-4 py-3 text-center " + tone.bg}>
              <p className={"text-3xl font-semibold tabular-nums " + tone.text}>{mine.percent}%</p>
              <p className="text-[11px] text-fg-muted">
                {exam.graded ? `${mine.grade}/${exam.points}` : "your score"}
                {mine.passed !== null && (mine.passed ? " · passed" : " · not passed")}
              </p>
            </div>
          )}
          {(mine.open_attempt_id || mine.can_start) ? (
            <Button data-ripple loading={busy} onClick={() => void start()} className="w-full justify-center">
              <Play size={14} aria-hidden="true" />
              {mine.open_attempt_id ? "Continue" : mine.attempts.length ? "Try again" : "Start"}
            </Button>
          ) : why && (
            <p className="rounded-lg bg-overlay px-3 py-2.5 text-center text-xs text-fg-muted">{why}</p>
          )}
        </section>
      </aside>

      <div className="min-w-0 space-y-5">
      <section className={CARD + " space-y-3 p-5"} aria-labelledby="exam-instructions-title">
        <h2 id="exam-instructions-title" className="text-sm font-semibold text-fg">Before you start</h2>
        {exam.instructions && <Markdown className="max-w-4xl">{exam.instructions}</Markdown>}
        {exam.one_way && (
          <p className="flex items-start gap-2.5 rounded-lg border border-warn/30 bg-warn/5 px-3.5 py-2.5 text-sm text-fg">
            <CircleAlert size={16} className="mt-0.5 shrink-0 text-warn" aria-hidden="true" />
            <span><b>No going back.</b> You get one question at a time. Once you go on to the next one, you can&apos;t return to it.</span>
          </p>
        )}
        <ul className={"max-w-4xl space-y-2.5 text-sm text-fg-muted " + (exam.instructions && !exam.one_way ? "border-t border-line pt-3" : "")}>
          {rules.map(([Icon, text]) => (
            <li key={text} className="flex items-start gap-2.5">
              <Icon size={15} className="mt-1 shrink-0 text-accent" aria-hidden="true" /> <span>{text}</span>
            </li>
          ))}
        </ul>
      </section>

      {mine.attempts.some((a) => a.status === "submitted") && (
        <section className="rounded-xl border border-line bg-panel" aria-labelledby="attempts-title">
          <h2 id="attempts-title" className="border-b border-line px-4 py-2.5 text-sm font-semibold text-fg">Your attempts</h2>
          <ul className="divide-y divide-line">
            {mine.attempts.filter((a) => a.status === "submitted").reverse().map((a) => (
              <li key={a.id}>
                <Link href={attemptHref(exam.course_id, exam.id, a.id)} className="group flex items-center gap-3 px-4 py-3 hover:bg-overlay">
                  <div className="min-w-0 flex-1">
                    <p className="flex items-center gap-2 text-sm font-medium text-fg group-hover:text-accent">
                      Attempt {a.number}
                      {a.id === mine.counting_id && mine.attempts.length > 1 && (
                        <span className="inline-flex items-center gap-1 text-[11px] font-medium text-ok"><CheckCircle2 size={11} aria-hidden="true" /> counts</span>
                      )}
                    </p>
                    <p className="text-[11px] text-fg-muted">
                      {formatWhen(a.submitted_at)} · took {tookText(a)}{a.timed_out && " · time ran out"}
                    </p>
                  </div>
                  <span className={"text-sm font-semibold tabular-nums " + scoreTone(a.percent).text}>{a.grading ? "Being graded" : `${a.percent}%`}</span>
                  <ChevronRight size={14} className="text-fg-subtle" aria-hidden="true" />
                </Link>
              </li>
            ))}
          </ul>
        </section>
      )}
      </div>
      </div>
    </>
  );
}
