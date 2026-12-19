"use client";

/** Instructors: keep the packets the capture view shows, for an exam question. */

import { useState } from "react";
import { Check, FileQuestion } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { MAX_KEPT_PACKETS, plural, saveCapture } from "@/lib/exams-api";
import { errorText, fieldErrors } from "@/lib/users-api";

export function SaveCaptureDialog({ sessionId, suggestedName, onClose, ...shown }: {
  sessionId: string;
  suggestedName: string;
  /** The packets shown, in order. */
  seqs: number[];
  /** How many of them were dropped. */
  drops: number;
  onClose: () => void;
}) {
  // As they were when it opened: the lab goes on running behind it.
  const [{ seqs, drops }] = useState(shown);
  const [name, setName] = useState(suggestedName.slice(0, 100));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<{ packets: number; missing: number } | null>(null);
  const tooMany = seqs.length > MAX_KEPT_PACKETS;

  async function save(e: React.FormEvent) {
    e.preventDefault();
    if (saved) return onClose();
    setBusy(true);
    setError(null);
    try {
      setSaved(await saveCapture(sessionId, name.trim(), seqs));
    } catch (err) {
      setError(Object.values(fieldErrors(err)).join(" ") || errorText(err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <DialogFrame title="Save for a question" icon={FileQuestion} onClose={onClose} onSubmit={(e) => void save(e)} wide
      submit={
        <button type="submit" disabled={busy || (!saved && (!name.trim() || tooMany))} data-ripple
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
          {saved ? "Done" : busy ? "Saving…" : "Save"}
        </button>
      }>
      {saved ? (
        <div role="status" className="space-y-1 text-xs text-fg">
          <p className="flex items-center gap-1.5 font-medium">
            <Check size={14} className="text-ok" aria-hidden="true" /> Saved {plural(saved.packets, "packet")}.
          </p>
          {saved.missing > 0 && (
            <p className="text-warn">{plural(saved.missing, "packet")} had already left the lab&apos;s capture buffer and {saved.missing === 1 ? "isn't" : "aren't"} in it.</p>
          )}
          <p className="text-fg-muted">When you write a question in the question bank, choose it under Packet capture.</p>
        </div>
      ) : tooMany ? (
        <p role="alert" className="text-xs text-danger">
          The list shows {seqs.length.toLocaleString()} packets, and a question can have {MAX_KEPT_PACKETS}. Use a display filter or
          capture on one link, then save what is left.
        </p>
      ) : (
        <>
          <label className="flex flex-col gap-1">
            <span className={LABEL}>Name</span>
            <input value={name} onChange={(e) => setName(e.target.value)} maxLength={100} autoFocus className={FIELD} />
          </label>
          <p className="text-xs text-fg-muted">
            Saves the {plural(seqs.length, "packet")} the list shows now, with {seqs.length === 1 ? "its" : "their"} headers. Students
            won&apos;t see this name.
          </p>
          {drops > 0 && (
            <p className="text-xs text-warn">
              {plural(drops, "packet")} {drops === 1 ? "shows" : "show"} as dropped, with the reason. If that gives the answer away,
              cancel and untick Drops first.
            </p>
          )}
        </>
      )}
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </DialogFrame>
  );
}
