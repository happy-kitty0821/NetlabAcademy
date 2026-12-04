"use client";

/**
 * /courses/<id>/gradebook — every student against every published
 * assignment, for the course's instructor and administrators.
 *
 * Each cell shows the grade, or where the work stands when there's no grade
 * yet, and opens that assignment.  Totals cover graded work only.  The
 * table scrolls sideways on small screens with the student column pinned.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, CalendarClock, Download, Gauge, RefreshCw, Search, Table2 } from "lucide-react";
import { assignmentHref, formatDue, formatWhen } from "@/lib/assignments-api";
import { downloadCsv, getGradebook, type Gradebook as Book, type GradebookCell, type GradebookColumn, type GradebookRow } from "@/lib/gradebook-api";
import { errorText } from "@/lib/users-api";

type Sort = "name" | "high" | "low" | "missing";

const SORTS: { value: Sort; label: string }[] = [
  { value: "name", label: "Name" },
  { value: "high", label: "Total, highest first" },
  { value: "low", label: "Total, lowest first" },
  { value: "missing", label: "Most missing" },
];

const BTN =
  "inline-flex items-center justify-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-medium " +
  "transition-colors disabled:cursor-not-allowed disabled:opacity-50";

export function Gradebook() {
  const { courseId } = useParams<{ courseId: string }>();
  const [book, setBook] = useState<Book | null>(null);
  const [error, setError] = useState<{ text: string; missing: boolean } | null>(null);
  const [loading, setLoading] = useState(false);
  const [query, setQuery] = useState("");
  const [sort, setSort] = useState<Sort>("name");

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
    const list = q
      ? book.students.filter((r) => r.student.full_name.toLowerCase().includes(q) || r.student.email.toLowerCase().includes(q))
      : [...book.students];
    const pct = (r: GradebookRow) => r.percent ?? -1;
    if (sort === "high") list.sort((a, b) => pct(b) - pct(a));
    if (sort === "low") list.sort((a, b) => (a.percent ?? 101) - (b.percent ?? 101));
    if (sort === "missing") list.sort((a, b) => b.missing - a.missing);
    return list;
  }, [book, query, sort]);

  if (error && !book) {
    return (
      <div className="mx-auto flex max-w-md flex-col items-center gap-3 py-16 text-center">
        <Table2 size={22} className="text-fg-subtle" aria-hidden="true" />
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
      <div className="mx-auto max-w-6xl space-y-4" aria-busy="true">
        <div className="h-16 animate-pulse rounded-xl bg-overlay" />
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
          {[0, 1, 2, 3].map((i) => <div key={i} className="h-20 animate-pulse rounded-xl bg-overlay" />)}
        </div>
        <div className="h-72 animate-pulse rounded-xl bg-overlay" />
      </div>
    );
  }

  const toGrade = book.assignments.reduce((n, a) => n + a.to_grade, 0);
  const missing = book.assignments.reduce((n, a) => n + a.missing, 0);
  const graded = book.students.filter((r) => r.percent !== null);
  const average = graded.length
    ? Math.round((graded.reduce((n, r) => n + (r.percent ?? 0), 0) / graded.length) * 10) / 10
    : null;

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <Link href={`/courses/${courseId}`} className="inline-flex items-center gap-1 text-xs text-fg-muted hover:text-fg">
        <ArrowLeft size={13} aria-hidden="true" /> {book.course.name}
      </Link>

      <header className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div className="min-w-0">
          <p className="text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
            {book.course.code && <span className="mr-2 font-mono text-accent">{book.course.code}</span>}
            Gradebook
          </p>
          <h1 className="truncate text-xl font-semibold text-fg">{book.course.name}</h1>
        </div>
        <div className="flex gap-2">
          <button type="button" data-ripple onClick={() => void load()} disabled={loading}
            className={BTN + " border-line bg-panel text-fg hover:bg-overlay"}>
            <RefreshCw size={13} className={loading ? "animate-spin" : ""} aria-hidden="true" /> Refresh
          </button>
          <button type="button" data-ripple onClick={() => downloadCsv(book)}
            disabled={book.students.length === 0}
            className={BTN + " border-accent bg-accent text-white hover:bg-accent-strong"}>
            <Download size={13} aria-hidden="true" /> Export CSV
          </button>
        </div>
      </header>

      <dl className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Stat label="Students" value={book.students.length} />
        <Stat label="To grade" value={toGrade} tone={toGrade ? "text-ok" : undefined}
          hint={toGrade ? "Turned in, waiting for a grade" : "Nothing waiting"} />
        <Stat label="Missing" value={missing} tone={missing ? "text-danger" : undefined}
          hint="Past due and not turned in" />
        <Stat label="Class average" value={average === null ? "—" : `${average}%`}
          hint="Of graded work" />
      </dl>

      {error && (
        <p role="alert" className="rounded-md border border-danger bg-danger/5 px-3 py-2 text-sm text-danger">
          {error.text}
        </p>
      )}

      <section className="rounded-xl border border-line bg-panel" aria-label="Grades">
        <div className="flex flex-col gap-2 border-b border-line p-3 sm:flex-row sm:items-center">
          <label className="relative sm:w-64">
            <span className="sr-only">Search students</span>
            <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search students"
              className="w-full rounded-md border border-line bg-panel py-1.5 pl-8 pr-2 text-[13px] text-fg outline-none focus:border-accent" />
          </label>
          <label className="flex items-center gap-2 text-xs text-fg-muted sm:ml-auto">
            Sort by
            <select value={sort} onChange={(e) => setSort(e.target.value as Sort)}
              className="rounded-md border border-line bg-panel px-2 py-1.5 text-xs text-fg outline-none focus:border-accent">
              {SORTS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
            </select>
          </label>
        </div>

        {book.students.length === 0 ? (
          <Empty title="No students yet" text="Students appear here once they join the course." />
        ) : book.assignments.length === 0 ? (
          <Empty title="No published assignments" text="Publish an assignment and it gets a column here." />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-separate border-spacing-0 text-sm">
              <thead>
                <tr className="text-left align-bottom">
                  <th scope="col"
                    className="sticky left-0 z-10 min-w-36 border-b border-line bg-panel px-3 py-2 text-xs font-medium uppercase tracking-wide text-fg-muted sm:min-w-52">
                    Student
                  </th>
                  {book.assignments.map((a) => <ColumnHead key={a.id} courseId={courseId} column={a} />)}
                  <th scope="col" className="border-b border-l border-line bg-overlay px-3 py-2 text-right text-xs font-medium uppercase tracking-wide text-fg-muted">
                    Total
                  </th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.student.id} className="group">
                    <th scope="row"
                      className="sticky left-0 z-10 border-b border-line bg-panel px-3 py-2 text-left font-normal group-hover:bg-overlay">
                      <div className="max-w-36 truncate font-medium text-fg sm:max-w-52">{r.student.full_name || r.student.email}</div>
                      <div className="hidden max-w-52 truncate text-xs text-fg-muted sm:block">{r.student.email}</div>
                    </th>
                    {book.assignments.map((a) => (
                      <td key={a.id} className="border-b border-line p-0 group-hover:bg-overlay/60">
                        <Cell courseId={courseId} column={a} cell={r.cells[a.id]} name={r.student.full_name || r.student.email} />
                      </td>
                    ))}
                    <td className="border-b border-l border-line bg-overlay/50 px-3 py-2 text-right tabular-nums">
                      {r.percent === null ? (
                        <span className="text-fg-subtle">—</span>
                      ) : (
                        <>
                          <div className="font-semibold text-fg">{r.percent}%</div>
                          <div className="text-[11px] text-fg-muted">{r.earned}/{r.possible}</div>
                        </>
                      )}
                    </td>
                  </tr>
                ))}
                {rows.length === 0 && (
                  <tr>
                    <td colSpan={book.assignments.length + 2} className="px-3 py-8 text-center text-sm text-fg-muted">
                      No students match “{query}”.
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

function Stat({ label, value, hint, tone }: { label: string; value: number | string; hint?: string; tone?: string }) {
  return (
    <div className="rounded-xl border border-line bg-panel px-4 py-3">
      <dt className="text-[11px] font-semibold uppercase tracking-wide text-fg-muted">{label}</dt>
      <dd className={"mt-0.5 text-2xl font-semibold tabular-nums " + (tone ?? "text-fg")}>{value}</dd>
      {hint && <dd className="truncate text-[11px] text-fg-subtle">{hint}</dd>}
    </div>
  );
}

function Empty({ title, text }: { title: string; text: string }) {
  return (
    <div className="px-4 py-12 text-center">
      <p className="text-sm font-medium text-fg">{title}</p>
      <p className="mt-1 text-xs text-fg-muted">{text}</p>
    </div>
  );
}

function ColumnHead({ courseId, column: a }: { courseId: string; column: GradebookColumn }) {
  return (
    <th scope="col" className="min-w-28 border-b border-l border-line px-3 py-2 font-normal">
      <Link href={assignmentHref(courseId, a.id)} title={a.title}
        className="line-clamp-2 max-w-40 text-[13px] font-semibold leading-snug text-fg hover:text-accent">
        {a.title}
      </Link>
      <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-[11px] text-fg-muted">
        <span>/{a.points}</span>
        {a.average !== null && <span title={`${a.graded} graded`}>avg {a.average}</span>}
        {a.due_at && (
          <span className="inline-flex items-center gap-0.5" title={`Due ${formatDue(a.due_at)}`}>
            <CalendarClock size={10} aria-hidden="true" />
            {new Date(a.due_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}
          </span>
        )}
      </div>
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
    body = (
      <span className="font-semibold tabular-nums text-fg">
        {cell.grade}
        {cell.state === "submitted" && (
          <span className="ml-1 inline-block h-1.5 w-1.5 rounded-full bg-ok align-middle" title="Turned in again: needs a new grade" />
        )}
      </span>
    );
  } else if (cell.state === "submitted") {
    body = <span className="rounded-full bg-ok/10 px-1.5 py-0.5 text-[11px] font-medium text-ok">To grade</span>;
  } else if (cell.state === "missing") {
    body = <span className="text-[11px] font-semibold uppercase tracking-wide text-danger">Missing</span>;
  } else if (cell.state === "in_progress") {
    body = <span className="text-[11px] text-accent">Working</span>;
  } else if (cell.state === "returned") {
    body = <span className="text-[11px] text-fg-muted">Returned</span>;
  } else {
    body = <span className="text-fg-subtle">—</span>;
  }
  return (
    <Link href={assignmentHref(courseId, column.id)} data-ripple title={cellTitle(name, column, cell)}
      className="flex min-h-12 flex-col justify-center px-3 py-2 text-fg hover:bg-accent-subtle/40 focus-visible:bg-accent-subtle/60">
      <span className="flex items-center gap-1">{body}</span>
      <span className="flex items-center gap-1.5 text-[10px] leading-tight text-fg-subtle">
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
  return (
    <p className="flex flex-wrap gap-x-4 gap-y-1 px-1 text-[11px] text-fg-muted">
      <span><strong className="text-fg">8</strong> grade</span>
      <span><span className="text-ok">To grade</span> turned in, not graded</span>
      <span><span className="mr-1 inline-block h-1.5 w-1.5 rounded-full bg-ok align-middle" />turned in again</span>
      <span><span className="font-semibold text-danger">MISSING</span> past due</span>
      <span><span className="text-warn">Ext</span> has an extension</span>
      <span className="inline-flex items-center gap-1"><Gauge size={11} aria-hidden="true" /> automatic checks score</span>
      <span>Totals count graded work only. Select a cell to open the assignment.</span>
    </p>
  );
}
