"use client";

/**
 * The part of the question form for lab questions: the lab students start
 * from, and the automatic checks that grade theirs.
 *
 * The question keeps its own copy of the starting lab.  Choosing a lab (or
 * the same one again, after changing it) takes it as it is at that moment,
 * when the question is saved.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { RefreshCw } from "lucide-react";
import { CheckList } from "@/components/courses/assignments/Checks";
import { FIELD, LABEL } from "@/components/courses/CourseDialogs";
import type { AssignmentCheck } from "@/lib/assignments-api";
import {
  cleanChecks, getQuestionLab, suggestQuestionChecks, type Question, type QuestionInput, type StartingLab,
} from "@/lib/exams-api";
import { listLabs, type LabSummary } from "@/lib/lab-api";
import { errorText } from "@/lib/users-api";

const KEEP = "keep";

export function LabAnswer({ form, question, errors, patch, onDialog }: {
  form: QuestionInput;
  /** The question being changed, if it isn't a new one. */
  question?: Question;
  errors: Record<string, string>;
  patch: (changes: Partial<QuestionInput>) => void;
  /** One of the checks' dialogs opened or closed. */
  onDialog: (open: boolean) => void;
}) {
  const [labs, setLabs] = useState<LabSummary[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const wanted = useRef("");
  const saved = question?.kind === "lab" ? question.lab : null;

  useEffect(() => {
    listLabs()
      // Work for an assignment is a student's, not a starting point.
      .then((all) => setLabs(all.filter((l) => !l.assignment && l.device_count > 0)))
      .catch(() => setLabs([]));
  }, []);

  const choose = useCallback(async (id: string) => {
    wanted.current = id;
    setError(null);
    if (!id || id === KEEP) {
      patch({ lab_id: undefined, lab: id === KEEP ? saved : null });
      return;
    }
    setBusy(true);
    try {
      const lab = await getQuestionLab(id);
      if (wanted.current === id) patch({ lab_id: id, lab });
    } catch (err) {
      if (wanted.current === id) setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }, [patch, saved]);

  const start: StartingLab | null = form.lab_id ? { lab_id: form.lab_id }
    : question && saved ? { question_id: question.id } : null;
  const devices = form.lab?.devices ?? [];
  const lost = form.checks.filter((c) => c.device && !devices.some((d) => d.id === c.device)).length;
  const mine = saved && labs?.some((l) => l.id === saved.id);

  async function saveChecks(checks: AssignmentCheck[]) {
    patch({ checks: start && checks.length ? (await cleanChecks(start, checks)).checks : checks });
  }

  return (
    <fieldset className="space-y-3">
      <legend className={LABEL + " mb-1.5"}>Starting lab</legend>
      <div className="space-y-1.5">
        <select value={form.lab_id ?? (form.lab ? KEEP : "")} disabled={!labs || busy} aria-label="Starting lab"
          onChange={(e) => void choose(e.target.value)} className={FIELD}
          aria-invalid={errors.lab_id ? true : undefined}>
          {!form.lab && <option value="">{labs ? (labs.length ? "Choose one of your labs" : "You have no labs with devices") : "Loading your labs…"}</option>}
          {saved && <option value={KEEP}>{saved.name} (as saved with this question)</option>}
          {labs?.map((l) => (
            <option key={l.id} value={l.id}>
              {l.name}{saved?.id === l.id ? " (as it is now)" : ""} · {l.device_count} device{l.device_count === 1 ? "" : "s"}
            </option>
          ))}
        </select>
        <p className="text-[11px] text-fg-muted">
          Every student gets their own copy, with the configurations saved in it. Your later changes to the lab don&apos;t
          reach the question{mine && !form.lab_id ? "." : " until you choose it here again."}
        </p>
        {mine && !form.lab_id && (
          <button type="button" data-ripple disabled={busy} onClick={() => void choose(saved.id)}
            className="inline-flex items-center gap-1 rounded-md px-2 py-1 text-xs font-medium text-accent hover:bg-accent-subtle disabled:opacity-50">
            <RefreshCw size={12} aria-hidden="true" /> Use the lab as it is now
          </button>
        )}
        {(error ?? errors.lab_id) && <p role="alert" className="text-[11px] text-danger">{error ?? errors.lab_id}</p>}
        {lost > 0 && (
          <p role="alert" className="text-[11px] text-warn">
            {lost === 1 ? "A check names a device" : `${lost} checks name devices`} this lab doesn&apos;t have. Change or
            remove {lost === 1 ? "it" : "them"}.
          </p>
        )}
      </div>
      <CheckList nested noun="question" checks={form.checks} devices={devices} onDialog={onDialog}
        className="rounded-lg border border-line p-3"
        about="These grade the question: the student gets the share of its points the checks passed. They run on the student's lab as it was last saved, and the exam saves it by itself, running configurations included. Students see them only when the exam shows its answers."
        noDevices="Choose the starting lab first: each check names a device in it."
        onSave={saveChecks}
        suggest={(solutionId) => suggestQuestionChecks(start!, form.checks, solutionId)} />
      {errors.checks && <p role="alert" className="text-[11px] text-danger">{errors.checks}</p>}
    </fieldset>
  );
}
