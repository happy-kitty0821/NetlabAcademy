"use client";

/**
 * Add many questions from a CSV file.  Choosing a file shows what would
 * happen to every row; nothing is saved until "Import".
 */

import { useRef, useState } from "react";
import { Download, FileUp } from "lucide-react";
import { DialogFrame } from "@/components/courses/CourseDialogs";
import { importQuestions, KIND_LABEL, plainText, plural, type QuestionImportResult } from "@/lib/exams-api";
import { errorText } from "@/lib/users-api";

const ACTION = {
  add: ["New", "border-ok/25 bg-ok/10 text-ok"],
  skip: ["Already there", "border-line bg-overlay text-fg-muted"],
  error: ["Error", "border-danger/25 bg-danger/10 text-danger"],
} as const;

export function QuestionImport({ onImported, onClose }: {
  onImported: (result: QuestionImportResult) => void;
  onClose: () => void;
}) {
  const input = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [publish, setPublish] = useState(false);
  const [shared, setShared] = useState(false);
  const [preview, setPreview] = useState<QuestionImportResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function run(next: File, commit: boolean) {
    setBusy(true);
    setError(null);
    try {
      const result = await importQuestions(next, { commit, publish, shared });
      if (commit) { onImported(result); return; }
      setPreview(result);
    } catch (err) {
      if (!commit) setPreview(null);
      setError(errorText(err));
    }
    setBusy(false);
  }

  const adding = preview?.counts.add ?? 0;

  return (
    <DialogFrame title="Import questions" icon={FileUp} wide="xl" onClose={onClose}
      onSubmit={(e) => { e.preventDefault(); if (file && adding) void run(file, true); }}
      submit={
        <button type="submit" disabled={busy || !adding} data-ripple
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
          {busy ? "Working…" : adding ? `Import ${plural(adding, "question")}` : "Import"}
        </button>
      }>
      <p className="text-xs leading-relaxed text-fg-muted">
        A CSV file with one question per row. It needs the columns <b>question</b>, <b>option_a</b>, <b>option_b</b>…
        and <b>correct</b> (the letters of the correct options, such as B or A C). Optional columns: type, explanation,
        exhibit, topic, difficulty, track and domain. A true or false question needs no options, just true or false
        under correct.
      </p>
      <p className="text-xs leading-relaxed text-fg-muted">
        Other types name themselves in the type column. <b>match</b>: write each option as “item =&gt; target”. <b>order</b>:
        list the items in the right order. <b>fill</b>: put the accepted answers under correct, with || between them.
        Subnetting problems, labs and AI answers to judge can&apos;t be imported; write those with “New question”.
      </p>
      <div className="flex flex-wrap gap-2">
        <input ref={input} type="file" accept=".csv,text/csv" className="sr-only" aria-label="CSV file" tabIndex={-1}
          onChange={(e) => {
            const next = e.target.files?.[0] ?? null;
            e.target.value = "";     // so the same file can be chosen again after a fix
            if (next) { setFile(next); void run(next, false); }
          }} />
        <button type="button" data-ripple disabled={busy} onClick={() => input.current?.click()}
          className="inline-flex items-center gap-1.5 rounded-md border border-accent px-3 py-1.5 text-xs font-semibold text-accent hover:bg-accent-subtle disabled:opacity-60">
          <FileUp size={13} aria-hidden="true" /> {file ? "Choose another file" : "Choose a CSV file"}
        </button>
        <a href="/samples/ccna-starter-questions.csv" download data-ripple
          className="inline-flex items-center gap-1.5 rounded-md border border-line px-3 py-1.5 text-xs font-medium text-fg hover:bg-overlay">
          <Download size={13} aria-hidden="true" /> Sample with CCNA starter questions
        </a>
      </div>
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}

      {preview && file && (
        <>
          <p className="text-xs text-fg" role="status">
            <b>{file.name}</b>: {plural(adding, "new question")}, {preview.counts.skip} already in your bank,{" "}
            {plural(preview.counts.error, "row")} with errors{preview.counts.error ? " (left out)" : ""}.
          </p>
          <ul className="max-h-72 divide-y divide-line overflow-y-auto rounded-lg border border-line">
            {preview.rows.map((r) => {
              const [label, tone] = ACTION[r.action];
              return (
                <li key={r.row} className="flex items-start gap-2.5 px-3 py-2 text-xs">
                  <span className="w-8 shrink-0 pt-0.5 text-right tabular-nums text-fg-subtle">{r.row}</span>
                  <div className="min-w-0 flex-1">
                    <p className="line-clamp-2 text-fg">{plainText(r.prompt) || <i className="text-fg-subtle">No question</i>}</p>
                    {r.error ? <p className="text-danger">{r.error}</p>
                      : r.kind && <p className="text-fg-subtle">{KIND_LABEL[r.kind]}</p>}
                  </div>
                  <span className={"shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium " + tone}>{label}</span>
                </li>
              );
            })}
          </ul>
          <div className="flex flex-col gap-1.5 text-xs text-fg">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={publish} onChange={(e) => setPublish(e.target.checked)} />
              Publish them right away (otherwise they start as drafts for you to check)
            </label>
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={shared} onChange={(e) => setShared(e.target.checked)} />
              Share them with other instructors
            </label>
          </div>
        </>
      )}
    </DialogFrame>
  );
}
