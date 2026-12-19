"use client";

/** Choosing how to download questions: a PDF to print, or an Excel file (instructors). */

import { useState } from "react";
import { Download, FileSpreadsheet, FileText } from "lucide-react";
import { DialogFrame } from "@/components/courses/CourseDialogs";
import { plural, type DownloadFormat } from "@/lib/exams-api";
import { errorText } from "@/lib/users-api";

const FORMATS = [
  ["pdf", FileText, "PDF", "To print or read, with diagrams and exhibits"],
  ["xlsx", FileSpreadsheet, "Excel", "One question per row"],
] as const;

export function DownloadQuestions({ count, name, what, download, onClose }: {
  count: number;
  /** The file's name, without its ending. */
  name: string;
  /** Which questions these are, in words. */
  what: string;
  download: (format: DownloadFormat, answers: boolean) => Promise<Blob>;
  onClose: () => void;
}) {
  const [format, setFormat] = useState<DownloadFormat>("pdf");
  const [answers, setAnswers] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function run() {
    setBusy(true);
    setError(null);
    try {
      const url = URL.createObjectURL(await download(format, answers));
      const a = document.createElement("a");
      a.href = url;
      a.download = `${name.replace(/[^\p{L}\p{N}_-]+/gu, "-").replace(/^-|-$/g, "") || "questions"}${answers ? "-answers" : ""}.${format}`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
      onClose();
    } catch (err) {
      setError(errorText(err));
      setBusy(false);
    }
  }

  return (
    <DialogFrame title="Download questions" icon={Download} wide onClose={onClose}
      onSubmit={(e) => { e.preventDefault(); void run(); }}
      submit={
        <button type="submit" disabled={busy} data-ripple
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:opacity-60">
          {busy ? "Preparing…" : `Download ${plural(count, "question")}`}
        </button>
      }>
      <p className="text-xs text-fg-muted">{what}</p>
      <fieldset className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        <legend className="sr-only">Format</legend>
        {FORMATS.map(([id, Icon, label, text]) => (
          <label key={id} data-ripple
            className={"flex cursor-pointer items-start gap-3 rounded-lg border px-3 py-2.5 has-focus-visible:ring-2 has-focus-visible:ring-accent " +
              (format === id ? "border-accent bg-accent-subtle/50" : "border-line hover:bg-overlay")}>
            <input type="radio" name="download-format" checked={format === id} onChange={() => setFormat(id)} className="sr-only" />
            <Icon size={18} className={"mt-0.5 shrink-0 " + (format === id ? "text-accent" : "text-fg-muted")} aria-hidden="true" />
            <span>
              <span className="block text-xs font-semibold text-fg">{label}</span>
              <span className="block text-[11px] text-fg-muted">{text}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <label className="flex items-start gap-2 text-xs text-fg">
        <input type="checkbox" className="mt-0.5" checked={answers} onChange={(e) => setAnswers(e.target.checked)} />
        <span>
          With the answers and explanations
          <span className="block text-[11px] text-fg-muted">
            {answers ? "For instructors: keep this file away from students."
              + (format === "xlsx" ? " Saved as CSV, most questions can be imported again." : "") : "A paper to hand out. Nothing in it gives an answer away."}
          </span>
        </span>
      </label>
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </DialogFrame>
  );
}
