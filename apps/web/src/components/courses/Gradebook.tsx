"use client";

/**
 * /courses/<id>/gradebook — every student against every published
 * assignment and graded exam, for the course's instructor and administrators.
 *
 * Each cell shows the grade (coloured by how good it is), or where the work
 * stands when there's no grade yet, and opens that assignment.  Totals
 * cover graded work only.  The table scrolls sideways on small screens
 * with the student column pinned; quick filters pick out the students with
 * work to grade or missing work.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import {
  AlertTriangle, CalendarClock, ChevronRight, Download, Gauge, Inbox, Percent, RefreshCw, Search, Table2, Users,
} from "lucide-react";
import { assignmentHref, formatDue, formatWhen } from "@/lib/assignments-api";
import { examHref, plural } from "@/lib/exams-api";
import { downloadCsv, getGradebook, type Gradebook as Book, type GradebookCell, type GradebookColumn, type GradebookRow } from "@/lib/gradebook-api";
import { errorText } from "@/lib/users-api";

type Sort = "name" | "high" | "low" | "missing";
type Show = "all" | "to_grade" | "missing";

const SORTS: { value: Sort; label: string }[] = [
  { value: "name", label: "Name" },
  { value: "high", label: "Total, highest first" },
  { value: "low", label: "Total, lowest first" },
  { value: "missing", label: "Most missing" },
];

const BTN =
  "inline-flex items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium " +
  "transition-colors disabled:cursor-not-allowed disabled:opacity-50";

/** Green from 80 %, amber from 50 %, red below. */
function tone(pct: number | null): { text: string; bg: string; bar: string } {
  if (pct === null) return { text: "text-fg-subtle", bg: "bg-overlay", bar: "bg-line" };
  if (pct >= 80) return { text: "text-ok", bg: "bg-ok/10", bar: "bg-ok" };
  if (pct >= 50) return { text: "text-warn", bg: "bg-warn/10", bar: "bg-warn" };
  return { text: "text-danger", bg: "bg-danger/10", bar: "bg-danger" };
}

function initials(name: string): string {
  const parts = name.replace(/@.*/, "").split(/[\s._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "?") + (parts[1]?.[0] ?? "")).toUpperCase();
}

const columnHref = (courseId: string, c: GradebookColumn) =>
  (c.type === "exam" ? examHref : assignmentHref)(courseId, c.id);

const needsGrade = (r: GradebookRow) => Object.values(r.cells).some((c) => c.state === "submitted");

export function Gradebook() {
  const { courseId } = useParams<{ courseId: string }>();
  const [book, setBook] = useState<Book | null>(null);
  const [error, setError] = useState<{ text: string; missing: boolean } | null>(null);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<Sort>("name");
  const [show, setShow] = useState<Show>("all");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      setBook(await getGradebook(courseId));
      setError(null);
    } catch (err) {
      const code = (err as { error?: { code?: string } })?.error?.code;
      setError({ text: errorText(err), missing: code === "not_found" || code === "permission_denied" });
    } finally {
      setLoading(false);
    }
  }, [courseId]);

  useEffect(() => { void load(); }, [load]);

  const rows = useMemo(() => {
    if (!book) return [];
    const q = query.trim().toLowerCase();
    let list = q
      ? book.students.filter((r) => r.student.full_name.toLowerCase().includes(q) || r.student.email.toLowerCase().includes(q))
      : [...book.students];
    if (show === "to_grade") list = list.filter(needsGrade);
    if (show === "missing") list = list.filter((r) => r.missing > 0);
    const pct = (r: GradebookRow) => r.percent ?? -1;
    if (sort === "high") list.sort((a, b) => pct(b) - pct(a));
    if (sort === "low") list.sort((a, b) => (a.percent ?? 101) - (b.percent ?? 101));
    if (sort === "missing") list.sort((a, b) => b.missing - a.missing);
    return list;
  }, [book, query, sort, show]);

  if (error && !book) {
    return (
      <div className="mx-auto flex max-w-md flex-col items-center gap-3 py-16 text-center">
        <span className="inline-flex h-11 w-11 items-center justify-center rounded-full bg-overlay text-fg-subtle">
          <Table2 size={20} aria-hidden="true" />
        </span>
        <p role="alert" className="text-sm text-fg">
          {error.missing ? "Only the course's instructor can see its gradebook." : error.text}
        </p>
        {error.missing
          ? <Link href={`/courses/${courseId}`} className="text-xs text-accent hover:underline">Back to the course</Link>
          : <button className="text-xs text-accent underline" onClick={() => void load()}>Retry</button>}
      </div>
    );
  }
  if (!book) {
    return (
      <div className="mx-auto max-w-7xl space-y-4" aria-busy="true">
        <div className="h-24 animate-pulse rounded-xl bg-overlay" />
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          {[0, 1, 2, 3].map((i) => <div key={i} className="h-24 animate-pulse rounded-xl bg-overlay" />)}
        </div>
        <div className="h-72 animate-pulse rounded-xl bg-overlay" />
      </div>
    );
  }

  const exams = book.assignments.filter((a) => a.type === "exam").length;
  const toGrade = book.assignments.reduce((n, a) => n + a.to_grade, 0);
  const missing = book.assignments.reduce((n, a) => n + a.missing, 0);
  const graded = book.students.filter((r) => r.percent !== null);
  const average = graded.length
    ? Math.round((graded.reduce((n, r) => n + (r.percent ?? 0), 0) / graded.length) * 10) / 10
    : null;
  const withToGrade = book.students.filter(needsGrade).length;
  const withMissing = book.students.filter((r) => r.missing > 0).length;
  const SHOWS: { value: Show; label: string; count: number }[] = [
    { value: "all", label: "Everyone", count: book.students.length },
    { value: "to_grade", label: "Work to grade", count: withToGrade },
    { value: "missing", label: "Missing work", count: withMissing },
  ];

  return (
    <div className="mx-auto max-w-7xl space-y-4">
      <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1 text-xs text-fg-muted">
        <Link href="/courses" className="hover:text-fg">Courses</Link>
        <ChevronRight size={12} className="shrink-0 text-fg-subtle" aria-hidden="true" />
        <Link href={`/courses/${courseId}`} className="truncate hover:text-fg">{book.course.name}</Link>
        <ChevronRight size={12} className="shrink-0 text-fg-subtle" aria-hidden="true" />
        <span className="text-fg">Gradebook</span>
      </nav>

      <header className="overflow-hidden rounded-xl border border-line bg-panel">
        <div className="h-1 bg-accent" aria-hidden="true" />
        <div className="flex flex-col gap-4 p-5 sm:flex-row sm:items-center">
          <span className="hidden h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-accent-subtle text-accent sm:inline-flex">
            <Table2 size={22} aria-hidden="true" />
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
              {book.course.code && <span className="mr-2 font-mono text-accent">{book.course.code}</span>}
              Gradebook
            </p>
            <h1 className="truncate text-xl font-semibold text-fg sm:text-2xl">{book.course.name}</h1>
            <p className="text-xs text-fg-muted">
              {book.students.length} student{book.students.length === 1 ? "" : "s"} ·{" "}
              {plural(book.assignments.length - exams, "published assignment")}
              {exams > 0 && ` · ${plural(exams, "graded exam")}`}
            </p>
          </div>
          <div className="flex gap-2">
            <button type="button" data-ripple onClick={() => void load()} disabled={loading}
              className={BTN + " border-line bg-panel text-fg hover:border-accent hover:bg-overlay"}>
              <RefreshCw size={13} className={loading ? "animate-spin" : ""} aria-hidden="true" /> Refresh
            </button>
            <button type="button" data-ripple onClick={() => downloadCsv(book)}
              disabled={book.students.length === 0}
              className={BTN + " border-accent bg-accent text-white hover:bg-accent-strong"}>
              <Download size={13} aria-hidden="true" /> Export CSV
            </button>
          </div>
        </div>
      </header>

      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Stat icon={Users} label="Students" value={book.students.length} hint={`${graded.length} with graded work`} />
        <Stat icon={Inbox} label="To grade" value={toGrade} tone={toGrade ? "text-ok" : undefined} iconTone="bg-ok/10 text-ok"
          hint={toGrade ? "Turned in, waiting for a grade" : "Nothing waiting"} />
        <Stat icon={AlertTriangle} label="Missing" value={missing} tone={missing ? "text-danger" : undefined}
          iconTone="bg-danger/10 text-danger" hint="Past due and not turned in" />
        <Stat icon={Percent} label="Class average" value={average === null ? "—" : `${average}%`}
          tone={tone(average).text} hint="Of graded work" bar={average} />
      </dl>

      {error && (
        <p role="alert" className="rounded-lg border border-danger/40 bg-danger/5 px-3 py-2 text-sm text-danger">
          {error.text}
        </p>
      )}

      <section className="overflow-hidden rounded-xl border border-line bg-panel" aria-label="Grades">
        <div className="flex flex-col gap-2 border-b border-line p-3 lg:flex-row lg:items-center">
          <div role="tablist" aria-label="Which students"
            className="inline-flex max-w-full overflow-x-auto rounded-lg border border-line bg-overlay p-0.5">
            {SHOWS.map((s) => (
              <button key={s.value} type="button" role="tab" aria-selected={show === s.value} onClick={() => setShow(s.value)}
                className={"whitespace-nowrap rounded-md px-2.5 py-1 text-xs font-medium transition-colors " +
                  (show === s.value ? "bg-panel text-fg shadow-sm" : "text-fg-muted hover:text-fg")}>
                {s.label} <span className="ml-0.5 tabular-nums text-fg-subtle">{s.count}</span>
              </button>
            ))}
          </div>
          <div className="flex flex-col gap-2 sm:flex-row sm:items-center lg:ml-auto">
            <label className="relative sm:w-64">
              <span className="sr-only">Search students</span>
              <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
              <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search students"
                className="w-full rounded-md border border-line bg-panel py-1.5 pl-8 pr-2 text-[13px] text-fg outline-none focus:border-accent" />
            </label>
            <label className="flex items-center gap-2 text-xs text-fg-muted">
              Sort
              <select value={sort} onChange={(e) => setSort(e.target.value as Sort)}
                className="rounded-md border border-line bg-panel px-2 py-1.5 text-xs text-fg outline-none focus:border-accent">
                {SORTS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
              </select>
            </label>
          </div>
        </div>

        {book.students.length === 0 ? (
          <Empty title="No students yet" text="Students appear here once they join the course." />
        ) : book.assignments.length === 0 ? (
          <Empty title="Nothing to grade yet" text="Published assignments and graded exams get a column here." />
        ) : (
          <div className="max-h-[70vh] overflow-auto">
            <table className="w-full border-separate border-spacing-0 text-sm">
              <thead>
                <tr className="text-left align-bottom">
                  <th scope="col"
                    className="sticky left-0 top-0 z-30 min-w-40 border-b border-line bg-overlay px-3 py-2.5 text-[11px] font-medium uppercase tracking-wide text-fg-muted sm:min-w-60">
                    Student
                  </th>
                  {book.assignments.map((a) => <ColumnHead key={a.id} courseId={courseId} column={a} />)}
                  <th scope="col" className="sticky right-0 top-0 z-30 min-w-28 border-b border-l border-line bg-overlay px-3 py-2.5 text-right text-[11px] font-medium uppercase tracking-wide text-fg-muted">
                    Total
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => {
                  const name = r.student.full_name || r.student.email;
                  const t = tone(r.percent);
                  return (
                    <tr key={r.student.id} className="group">
                      <th scope="row"
                        className="sticky left-0 z-10 border-b border-line bg-panel px-3 py-2 text-left font-normal group-hover:bg-overlay">
                        <div className="flex items-center gap-2.5">
                          <span aria-hidden="true"
                            className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-accent-subtle text-[11px] font-semibold text-accent">
                            {initials(name)}
                          </span>
                          <div className="min-w-0">
                            <div className="max-w-28 truncate font-medium text-fg sm:max-w-48">{name}</div>
                            <div className="hidden max-w-48 truncate text-xs text-fg-muted sm:block">{r.student.email}</div>
                          </div>
                          {r.missing > 0 && (
                            <span className="ml-auto shrink-0 rounded-full bg-danger/10 px-1.5 text-[10px] font-semibold tabular-nums text-danger"
                              title={`${r.missing} missing`}>
                              {r.missing}
                            </span>
                          )}
                        </div>
                      </th>
                      {book.assignments.map((a) => (
                        <td key={a.id} className="border-b border-l border-line/60 p-0 group-hover:bg-overlay/60">
                          <Cell courseId={courseId} column={a} cell={r.cells[a.id]} name={name} />
                        </td>
                      ))}
                      <td className="sticky right-0 z-10 border-b border-l border-line bg-panel px-3 py-2 text-right tabular-nums group-hover:bg-overlay">
                        {r.percent === null ? (
                          <span className="text-fg-subtle">—</span>
                        ) : (
                          <>
                            <div className={"font-semibold " + t.text}>{r.percent}%</div>
                            <div className="text-[11px] text-fg-muted">{r.earned}/{r.possible}</div>
                            <div className="ml-auto mt-1 h-1 w-16 overflow-hidden rounded-full bg-overlay">
                              <div className={"h-full rounded-full " + t.bar} style={{ width: `${Math.min(100, r.percent)}%` }} />
                            </div>
                          </>
                        )}
                      </td>
                    </tr>
                  );
                })}
                {rows.length === 0 && (
                  <tr>
                    <td colSpan={book.assignments.length + 2} className="px-3 py-10 text-center text-sm text-fg-muted">
                      {query ? <>No students match “{query}”.</> : show === "to_grade" ? "No work waiting for a grade." : "No missing work."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        )}
      </section>

      <Legend />
    </div>
  );
}

function Stat({ icon: Icon, label, value, hint, tone: valueTone, iconTone, bar }: {
  icon: React.ElementType; label: string; value: number | string; hint?: string; tone?: string; iconTone?: string;
  /** A percentage to show as a bar. */
  bar?: number | null;
}) {
  return (
    <div className="rounded-xl border border-line bg-panel px-4 py-3.5">
      <dt className="flex min-w-0 items-center gap-2 truncate text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
        <span className={"hidden h-6 w-6 shrink-0 items-center justify-center rounded-md sm:inline-flex " + (iconTone ?? "bg-accent-subtle text-accent")}>
          <Icon size={13} aria-hidden="true" />
        </span>
        {label}
      </dt>
      <dd className={"mt-1.5 text-2xl font-semibold tabular-nums " + (valueTone ?? "text-fg")}>{value}</dd>
      {bar !== undefined && (
        <dd className="mt-1 h-1 overflow-hidden rounded-full bg-overlay" aria-hidden="true">
          <div className={"h-full rounded-full " + tone(bar).bar} style={{ width: `${bar ?? 0}%` }} />
        </dd>
      )}
      {hint && <dd className="mt-0.5 truncate text-[11px] text-fg-subtle">{hint}</dd>}
    </div>
  );
}

function Empty({ title, text }: { title: string; text: string }) {
  return (
    <div className="px-4 py-14 text-center">
      <Table2 size={20} className="mx-auto text-fg-subtle" aria-hidden="true" />
      <p className="mt-2 text-sm font-medium text-fg">{title}</p>
      <p className="mt-1 text-xs text-fg-muted">{text}</p>
    </div>
  );
}

function ColumnHead({ courseId, column: a }: { courseId: string; column: GradebookColumn }) {
  const avgPct = a.average !== null && a.points ? Math.round((a.average / a.points) * 100) : null;
  return (
    <th scope="col" className="sticky top-0 z-20 min-w-32 border-b border-l border-line bg-overlay px-3 py-2 font-normal">
      <Link href={columnHref(courseId, a)} title={a.title}
        className="line-clamp-2 max-w-44 text-[13px] font-semibold leading-snug text-fg hover:text-accent">
        {a.title}
      </Link>
      <div className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-0.5 text-[11px] text-fg-muted">
        {a.type === "exam" && <span className="rounded bg-accent-subtle px-1 font-medium text-accent">Exam</span>}
        <span className="tabular-nums">/{a.points}</span>
        {a.average !== null && (
          <span className={"tabular-nums " + tone(avgPct).text} title={`${a.graded} graded`}>avg {a.average}</span>
        )}
        {a.due_at && (
          <span className="inline-flex items-center gap-0.5" title={`${a.type === "exam" ? "Closes" : "Due"} ${formatDue(a.due_at)}`}>
            <CalendarClock size={10} aria-hidden="true" />
            {new Date(a.due_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}
          </span>
        )}
      </div>
      {(a.to_grade > 0 || a.missing > 0) && (
        <div className="mt-1 flex gap-1 text-[10px] font-semibold">
          {a.to_grade > 0 && <span className="rounded-full bg-ok/10 px-1.5 text-ok">{a.to_grade} to grade</span>}
          {a.missing > 0 && <span className="rounded-full bg-danger/10 px-1.5 text-danger">{a.missing} missing</span>}
        </div>
      )}
    </th>
  );
}

function cellTitle(name: string, column: GradebookColumn, cell: GradebookCell): string {
  const parts = [`${name} · ${column.title}`];
  if (cell.grade !== null) parts.push(`Grade ${cell.grade}/${column.points}`);
  if (cell.submitted_at) parts.push(`Turned in ${formatWhen(cell.submitted_at)}${cell.late ? " (late)" : ""}`);
  if (cell.check_total) parts.push(`Checks ${cell.check_score}/${cell.check_total}`);
  if (cell.extended) parts.push("Has an extension");
  return parts.join("\n");
}

function Cell({ courseId, column, cell, name }: {
  courseId: string; column: GradebookColumn; cell: GradebookCell | undefined; name: string;
}) {
  if (!cell) return null;
  let body: React.ReactNode;
  if (cell.grade !== null) {
    const t = tone(column.points ? Math.round((cell.grade / column.points) * 100) : null);
    body = (
      <span className={"inline-flex items-center gap-1 rounded-md px-1.5 py-0.5 font-semibold tabular-nums " + t.bg + " " + t.text}>
        {cell.grade}
        {cell.state === "submitted" && (
          <span className="inline-block h-1.5 w-1.5 rounded-full bg-ok" title="Turned in again: needs a new grade" />
        )}
      </span>
    );
  } else if (cell.state === "submitted") {
    body = <span className="rounded-full border border-ok/30 bg-ok/10 px-1.5 py-0.5 text-[11px] font-medium text-ok">To grade</span>;
  } else if (cell.state === "missing") {
    body = <span className="rounded-full bg-danger/10 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-danger">Missing</span>;
  } else if (cell.state === "in_progress") {
    body = <span className="text-[11px] text-accent">Working</span>;
  } else if (cell.state === "returned") {
    body = <span className="text-[11px] text-fg-muted">Returned</span>;
  } else {
    body = <span className="text-fg-subtle">—</span>;
  }
  return (
    <Link href={columnHref(courseId, column)} data-ripple title={cellTitle(name, column, cell)}
      className="flex min-h-14 flex-col justify-center gap-0.5 px-3 py-2 text-fg hover:bg-accent-subtle/40 focus-visible:bg-accent-subtle/60">
      <span className="flex items-center gap-1">{body}</span>
      <span className="flex items-center gap-1.5 text-[10px] leading-tight text-fg-subtle">
        {cell.grade !== null && cell.state === "missing" && <span className="font-semibold uppercase text-danger">Missing</span>}
        {cell.late && cell.state !== "missing" && <span className="font-semibold uppercase text-danger">Late</span>}
        {cell.extended && <span className="inline-flex items-center gap-0.5 text-warn" title="Has an extension"><CalendarClock size={10} aria-hidden="true" />Ext</span>}
        {cell.check_total ? (
          <span className="inline-flex items-center gap-0.5 tabular-nums" title="Automatic checks">
            <Gauge size={10} aria-hidden="true" />{cell.check_score}/{cell.check_total}
          </span>
        ) : null}
      </span>
    </Link>
  );
}

function Legend() {
  const chip = "inline-flex items-center gap-1.5 rounded-full border border-line bg-panel px-2 py-0.5";
  return (
    <div className="flex flex-wrap items-center gap-1.5 px-1 text-[11px] text-fg-muted">
      <span className={chip}><span className="rounded bg-ok/10 px-1 font-semibold text-ok">9</span> 80 % or more</span>
      <span className={chip}><span className="rounded bg-warn/10 px-1 font-semibold text-warn">6</span> 50–79 %</span>
      <span className={chip}><span className="rounded bg-danger/10 px-1 font-semibold text-danger">3</span> below 50 %</span>
      <span className={chip}><span className="text-ok">To grade</span> turned in</span>
      <span className={chip}><span className="h-1.5 w-1.5 rounded-full bg-ok" /> turned in again</span>
      <span className={chip}><span className="font-semibold text-danger">MISSING</span> past due</span>
      <span className={chip}><span className="text-warn">Ext</span> extension</span>
      <span className={chip}><Gauge size={11} aria-hidden="true" /> checks score</span>
      <span className="ml-1">Totals count graded work only: missing work counts once you grade it. Select a cell to open the assignment or exam.</span>
    </div>
  );
}
