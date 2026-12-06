"use client";

/**
 * Import many people from a CSV file (admins).  Choosing a file shows what
 * would happen to every row; nothing is saved until "Import".  New
 * accounts are created as invited and, by default, emailed their
 * invitation; students can be enrolled in a course at the same time.
 */

import { useRef, useState } from "react";
import { Download, FileUp, RotateCcw } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card, CardBody } from "@/components/ui/Card";
import { courseLabel, type Course } from "@/lib/courses-api";
import { errorText, fieldErrors, importUsers, type ImportResult, type ImportRow } from "@/lib/users-api";
import type { Role } from "@/types/api";

const TEMPLATE =
  "email,first_name,last_name,role\n" +
  "nia.new@example.edu,Nia,New,student\n" +
  "tom.teach@example.edu,Tom,Teach,instructor\n";

const selectClass =
  "w-full px-2 py-1.5 text-sm rounded-md bg-panel text-fg border border-line " +
  "focus:outline-none focus:border-accent disabled:opacity-60";

const labelClass = "text-xs font-medium text-fg-muted uppercase tracking-wide";

const ROLE_LABEL: Record<Role, string> = { student: "Student", instructor: "Instructor", admin: "Administrator" };

function plural(n: number, one: string, many = `${one}s`) {
  return `${n} ${n === 1 ? one : many}`;
}

function downloadTemplate() {
  const url = URL.createObjectURL(new Blob([TEMPLATE], { type: "text/csv" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "netlab-users.csv";
  link.click();
  URL.revokeObjectURL(url);
}

function ResultBadge({ row }: { row: ImportRow }) {
  const [tone, label] =
    row.result === "new" ? ["border-ok/25 bg-ok/10 text-ok", "New"]
    : row.result === "existing" ? ["border-line bg-overlay text-fg-muted", "Exists"]
    : ["border-danger/25 bg-danger/10 text-danger", "Error"];
  return <span className={"rounded-full border px-2 py-0.5 text-[11px] font-medium " + tone}>{label}</span>;
}

const COURSE_TEXT: Record<NonNullable<ImportRow["course"]>, string> = {
  enrol: "Will be enrolled",
  already: "Already enrolled",
  skip: "Not enrolled",
};

export function ImportUsers({ courses, onClose, onImported }: {
  courses: Course[];
  onClose: () => void;
  /** After a successful import, with its result (the page reloads the list). */
  onImported: (result: ImportResult) => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [defaultRole, setDefaultRole] = useState<Role>("student");
  const [courseId, setCourseId] = useState("");
  const [sendInvites, setSendInvites] = useState(true);
  const [preview, setPreview] = useState<ImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState<"check" | "import" | null>(null);
  const [showAll, setShowAll] = useState(false);

  const active = courses.filter((c) => c.status === "active");

  async function check(next: { file?: File | null; defaultRole?: Role; courseId?: string } = {}) {
    const f = next.file !== undefined ? next.file : file;
    if (!f) return;
    setBusy("check");
    setError(null);
    try {
      setPreview(await importUsers(f, {
        commit: false, sendInvites,
        defaultRole: next.defaultRole ?? defaultRole,
        courseId: (next.courseId ?? courseId) || undefined,
      }));
    } catch (err) {
      setPreview(null);
      const fields = fieldErrors(err);
      setError(fields.file ?? fields.course_id ?? errorText(err));
    } finally {
      setBusy(null);
    }
  }

  async function runImport() {
    if (!file) return;
    setBusy("import");
    setError(null);
    try {
      onImported(await importUsers(file, {
        commit: true, sendInvites, defaultRole, courseId: courseId || undefined,
      }));
    } catch (err) {
      const fields = fieldErrors(err);
      setError(fields.file ?? fields.course_id ?? errorText(err));
      setBusy(null);
    }
  }

  function pick(f: File | null) {
    setFile(f);
    setPreview(null);
    setShowAll(false);
    if (f) void check({ file: f });
  }

  const s = preview?.summary;
  // Errors first, so they are seen even in a long file.
  const ordered = preview
    ? [...preview.rows].sort((a, b) => Number(b.result === "error") - Number(a.result === "error") || a.row - b.row)
    : [];
  const shown = showAll ? ordered : ordered.slice(0, 50);
  const canImport = !!s && (s.new > 0 || s.enrol > 0) && busy === null;

  return (
    <Card>
      <CardBody className="space-y-4">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div>
            <h2 className="text-sm font-semibold text-fg">Import from a CSV file</h2>
            <p className="mt-0.5 text-xs text-fg-muted">
              One person per line, with an <code>email</code> column; <code>first_name</code>, <code>last_name</code> and{" "}
              <code>role</code> are optional. Up to 500 people per file. Excel: Save As, &quot;CSV UTF-8&quot;.
            </p>
          </div>
          <Button size="sm" variant="secondary" onClick={downloadTemplate}>
            <Download size={13} aria-hidden="true" /> Template
          </Button>
        </div>

        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <div className="flex flex-col gap-1 sm:col-span-2 lg:col-span-1">
            <span className={labelClass}>File</span>
            <input ref={input} type="file" accept=".csv,.txt,text/csv" className="sr-only" id="import-file"
              onChange={(e) => pick(e.target.files?.[0] ?? null)} />
            <Button variant="secondary" onClick={() => input.current?.click()} disabled={busy !== null}>
              <FileUp size={14} aria-hidden="true" />
              <span className="truncate">{file ? file.name : "Choose a CSV file"}</span>
            </Button>
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="import-role" className={labelClass}>Role when not given</label>
            <select id="import-role" value={defaultRole} className={selectClass} disabled={busy !== null}
              onChange={(e) => { const r = e.target.value as Role; setDefaultRole(r); void check({ defaultRole: r }); }}>
              {(Object.keys(ROLE_LABEL) as Role[]).map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
            </select>
          </div>
          <div className="flex flex-col gap-1">
            <label htmlFor="import-course" className={labelClass}>Enrol students in</label>
            <select id="import-course" value={courseId} className={selectClass} disabled={busy !== null}
              onChange={(e) => { setCourseId(e.target.value); void check({ courseId: e.target.value }); }}>
              <option value="">No course</option>
              {active.map((c) => <option key={c.id} value={c.id}>{courseLabel(c)}</option>)}
            </select>
          </div>
          <label className="flex items-start gap-2 self-end pb-1.5 text-sm text-fg">
            <input type="checkbox" checked={sendInvites} onChange={(e) => setSendInvites(e.target.checked)}
              className="mt-0.5 h-3.5 w-3.5 accent-[var(--accent)]" />
            <span>
              Email the invitations
              <span className="block text-xs text-fg-muted">Otherwise, send them later with Resend invite.</span>
            </span>
          </label>
        </div>

        {busy === "check" && <p className="text-sm text-fg-muted">Checking the file…</p>}
        {error && (
          <div role="alert" className="rounded-md border border-danger/25 bg-danger/10 px-3 py-2.5 text-sm text-danger">
            {error}
          </div>
        )}

        {preview && s && (
          <div className="space-y-3">
            <p className="text-sm text-fg" role="status">
              {plural(s.total, "person", "people")}: <strong>{s.new} new</strong>
              {s.existing > 0 && <>, {s.existing} already {s.existing === 1 ? "has an account" : "have accounts"}</>}
              {s.errors > 0 && <>, <span className="text-danger">{plural(s.errors, "line")} with errors (left out)</span></>}
              {preview.course && <>; {s.enrol} will be enrolled in {preview.course.name}</>}.
            </p>
            {preview.ignored_columns.length > 0 && (
              <p className="text-xs text-fg-muted">Ignored columns: {preview.ignored_columns.join(", ")}</p>
            )}

            <div className="-mx-5 overflow-x-auto px-5">
              <table className="w-full min-w-[640px] text-sm">
                <thead>
                  <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-fg-muted">
                    <th className="py-2 pr-3 font-medium">Line</th>
                    <th className="py-2 pr-3 font-medium">Person</th>
                    <th className="py-2 pr-3 font-medium">Role</th>
                    <th className="py-2 pr-3 font-medium">Result</th>
                    <th className="py-2 font-medium">Details</th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((r) => (
                    <tr key={r.row} className="border-b border-line last:border-0 align-top">
                      <td className="py-2 pr-3 text-fg-muted tabular-nums">{r.row}</td>
                      <td className="py-2 pr-3">
                        <div className="text-fg">{[r.first_name, r.last_name].filter(Boolean).join(" ") || "—"}</div>
                        <div className="text-xs text-fg-muted break-all">{r.email || "(no email)"}</div>
                      </td>
                      <td className="py-2 pr-3 text-fg-muted">{ROLE_LABEL[r.role]}</td>
                      <td className="py-2 pr-3"><ResultBadge row={r} /></td>
                      <td className="py-2 text-xs">
                        {r.errors.map((e) => <div key={e} className="text-danger">{e}</div>)}
                        {r.notes.map((n) => <div key={n} className="text-fg-muted">{n}</div>)}
                        {r.course && r.course !== "skip" && <div className="text-fg-muted">{COURSE_TEXT[r.course]}</div>}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {ordered.length > shown.length && (
              <button type="button" onClick={() => setShowAll(true)} className="text-xs font-medium text-accent hover:underline">
                Show all {ordered.length} lines
              </button>
            )}
          </div>
        )}

        <div className="flex flex-wrap justify-end gap-2">
          {file && (
            <Button variant="ghost" onClick={() => { if (input.current) input.current.value = ""; pick(null); }}
              disabled={busy !== null}>
              <RotateCcw size={14} aria-hidden="true" /> Choose another file
            </Button>
          )}
          <Button variant="secondary" onClick={onClose} disabled={busy === "import"}>Cancel</Button>
          <Button onClick={() => void runImport()} disabled={!canImport} loading={busy === "import"}>
            {s && s.new > 0
              ? `Import ${plural(s.new, "person", "people")}`
              : s && s.enrol > 0 ? `Enrol ${s.enrol}` : "Import"}
          </Button>
        </div>
      </CardBody>
    </Card>
  );
}
