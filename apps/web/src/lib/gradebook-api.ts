/**
 * Course gradebook: /api/v1/courses/<id>/gradebook/ (the course's managers).
 *
 * Every enrolled student against every published assignment and graded
 * exam (exams are columns with type "exam", after the assignments).  The CSV
 * export is built here from the same data, so it matches the page.
 */

import { apiFetch } from "./api";
import type { CoursePerson } from "./courses-api";
import { STATE_LABEL, type SubmissionState } from "./assignments-api";

export interface GradebookColumn {
  id: string;
  type: "assignment" | "exam";
  title: string;
  points: number;
  /** An exam's closing time. */
  due_at: string | null;
  has_checks: boolean;
  /** Students with a grade, turned in and waiting for one, and missing. */
  graded: number;
  to_grade: number;
  missing: number;
  /** Mean grade of the graded work (null until something is graded). */
  average: number | null;
}

export interface GradebookCell {
  state: SubmissionState;
  grade: number | null;
  late: boolean;
  submitted_at: string | null;
  check_score: number | null;
  check_total: number | null;
  /** The student has an extension on this assignment. */
  extended: boolean;
}

export interface GradebookRow {
  student: CoursePerson;
  cells: Record<string, GradebookCell>;
  /** Totals over graded work only. */
  earned: number;
  possible: number;
  percent: number | null;
  missing: number;
}

export interface Gradebook {
  course: { id: string; name: string; code: string };
  assignments: GradebookColumn[];
  students: GradebookRow[];
}

export function getGradebook(courseId: string): Promise<Gradebook> {
  return apiFetch<Gradebook>(`/courses/${courseId}/gradebook/`);
}

/**
 * One CSV cell.  Quoted when needed, and text that a spreadsheet would run
 * as a formula (=, +, -, @ at the start) is prefixed with an apostrophe.
 */
function csvCell(value: string | number | null): string {
  if (value === null) return "";
  let text = String(value);
  if (typeof value === "string" && /^[=+\-@\t\r]/.test(text)) text = `'${text}`;
  return /[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
}

/** The gradebook as CSV: a grade column (or the state, when ungraded) per assignment. */
export function gradebookCsv(book: Gradebook): string {
  const header = [
    "Student", "Email",
    ...book.assignments.map((a) => `${a.title} (/${a.points})`),
    "Points earned", "Points possible", "Percent", "Missing",
  ];
  const rows = book.students.map((r) => [
    r.student.full_name || r.student.email,
    r.student.email,
    ...book.assignments.map((a) => {
      const cell = r.cells[a.id];
      if (!cell) return "";
      if (cell.grade !== null) return cell.grade;
      return STATE_LABEL[cell.state] + (cell.late ? " (late)" : "");
    }),
    r.earned, r.possible, r.percent, r.missing,
  ]);
  return toCsv([header, ...rows]);
}

const toCsv = (rows: (string | number | null)[][]) =>
  rows.map((row) => row.map(csvCell).join(",")).join("\r\n") + "\r\n";

/** Save rows as "<name>-2026-12-04.csv". */
export function saveCsv(name: string, rows: (string | number | null)[][]): void {
  saveFile(name, toCsv(rows));
}

/** Save the CSV with a name like "NET101-gradebook-2026-12-04.csv". */
export function downloadCsv(book: Gradebook): void {
  const label = (book.course.code || book.course.name).replace(/[^\w-]+/g, "-").replace(/^-|-$/g, "");
  saveFile(`${label || "course"}-gradebook`, gradebookCsv(book));
}

function saveFile(name: string, csv: string): void {
  // A BOM so Excel reads names with accents correctly.
  const blob = new Blob(["﻿" + csv], { type: "text/csv;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `${name.replace(/[^\w-]+/g, "-").replace(/^-|-$/g, "")}-${new Date().toISOString().slice(0, 10)}.csv`;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
