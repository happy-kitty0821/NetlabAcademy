"use client";

/**
 * Points an instructor changes by hand: the dialog that changes them, and
 * the history of it.  Every change needs a reason and stays in the history.
 */

import { useState } from "react";
import { PencilLine } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { formatWhen } from "@/lib/assignments-api";
import { changePoints, plural, type Attempt, type AttemptItem, type GradeChange } from "@/lib/exams-api";
import { errorText, fieldErrors } from "@/lib/users-api";

const round = (n: number) => Math.round(n * 100) / 100;
const person = (p: { full_name: string; email: string } | null) => p?.full_name || p?.email || "Someone";

export function PointsDialog({ attempt, item, onSaved, onClose }: {
  attempt: Attempt;
  item: AttemptItem;
  onSaved: (attempt: Attempt) => void;
  onClose: () => void;
}) {
  const now = round((item.result?.credit ?? 0) * item.points);
  const automatic = item.result?.auto_credit == null ? null : round(item.result.auto_credit * item.points);
  const [points, setPoints] = useState(String(now));
  const [reason, setReason] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);

  async function save(value: number | null) {
    setErrors({});
    if (value !== null && (!points.trim() || Number.isNaN(value))) return setErrors({ points: "Give a number of points." });
    if (!reason.trim()) return setErrors({ reason: "Say why the points change." });
    setBusy(true);
    try {
      onSaved(await changePoints(attempt.id, item.position, value, reason));
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
      setBusy(false);
    }
  }
  const button = "rounded-md border px-3 py-1.5 text-xs font-semibold disabled:opacity-60 ";
  const other = Object.entries(errors).filter(([k]) => k !== "points" && k !== "reason").map(([, v]) => v).join(" ");

  return (
    <DialogFrame title={`Points for question ${item.position}`} icon={PencilLine} wide onClose={onClose}
      onSubmit={(e) => { e.preventDefault(); void save(Number(points)); }}
      submit={
        <>
          {automatic !== null && (
            <button type="button" disabled={busy} data-ripple onClick={() => void save(null)}
              className={button + "border-line bg-surface text-fg hover:bg-overlay"}>
              Back to {automatic}
            </button>
          )}
          <button type="submit" disabled={busy} data-ripple className={button + "border-accent bg-accent text-white"}>
            {busy ? "Saving…" : "Change points"}
          </button>
        </>
      }>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Points</span>
        <span className="flex items-center gap-2 text-sm text-fg-muted">
          <input type="number" min={0} max={item.points} step="any" value={points} autoFocus
            onChange={(e) => setPoints(e.target.value)} className={FIELD + " max-w-28"} aria-invalid={errors.points ? true : undefined} />
          of {item.points}
        </span>
        <span className="text-[11px] text-fg-muted">
          Now {now}.{automatic !== null && ` The automatic grading gave ${automatic}.`}
        </span>
        {errors.points && <span role="alert" className="text-[11px] text-danger">{errors.points}</span>}
      </label>
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Reason</span>
        <textarea value={reason} onChange={(e) => setReason(e.target.value)} rows={3} maxLength={1000} className={FIELD + " resize-y"}
          placeholder="e.g. The second option is right as well" aria-invalid={errors.reason ? true : undefined} />
        {errors.reason && <span role="alert" className="text-[11px] text-danger">{errors.reason}</span>}
      </label>
      <p className="text-[11px] text-fg-muted">
        The student is notified, and sees the reason with the question when the exam shows its answers. The change stays in
        the history of this attempt.
      </p>
      {other && <p role="alert" className="text-xs text-danger">{other}</p>}
    </DialogFrame>
  );
}

/** Every change to an attempt's points, newest first (instructors). */
export function ChangeHistory({ changes }: { changes: GradeChange[] }) {
  if (!changes.length) return null;
  return (
    <section className="rounded-xl border border-line bg-panel" aria-labelledby="changes-title">
      <h2 id="changes-title" className="border-b border-line px-4 py-2.5 text-sm font-semibold text-fg">Changes to the points</h2>
      <ul className="divide-y divide-line">
        {[...changes].reverse().map((c, i) => (
          <li key={changes.length - i} className="px-4 py-2.5 text-xs">
            <p className="text-fg">
              <b>Question {c.position}</b>: {c.old_points} to {c.new_points} of {plural(c.possible, "point")}
              {c.automatic && " (back to the automatic grading)"}
              <span className="text-fg-muted"> · score {c.old_percent}% to {c.new_percent}%</span>
            </p>
            <p className="mt-0.5 whitespace-pre-wrap break-words text-fg-muted">{c.reason}</p>
            <p className="mt-0.5 text-[11px] text-fg-subtle">{person(c.by)}, {formatWhen(c.created_at)}</p>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Why this question's points aren't the automatic ones. */
export function ChangeNote({ change }: { change: GradeChange | null | undefined }) {
  if (!change) return null;
  return (
    <div className="mt-4 rounded-lg border border-line bg-overlay/60 px-3.5 py-2.5 text-xs">
      <p className="font-semibold text-fg">
        {person(change.by)} gave {change.new_points} of {plural(change.possible, "point")}
      </p>
      <p className="mt-0.5 whitespace-pre-wrap break-words text-fg-muted">{change.reason}</p>
    </div>
  );
}
