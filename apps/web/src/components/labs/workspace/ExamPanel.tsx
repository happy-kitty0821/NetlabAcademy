"use client";

/**
 * ExamPanel — the exam question a lab belongs to, beside the canvas: the
 * task, whether the work is saved, and the way back to the exam.
 */

import { ArrowLeft, Check, CloudOff, LoaderCircle } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Markdown } from "@/components/ui/Markdown";
import { DiagramView } from "@/components/exams/Diagram";
import { PacketCapture } from "@/components/exams/PacketCapture";
import { Exhibit } from "@/components/exams/QuestionView";
import { formatWhen } from "@/lib/assignments-api";
import { attemptCaptureHref, type ExamLab } from "@/lib/exams-api";
import type { ExamSaving } from "./useExamLab";

export function ExamPanel({ exam, saving, leaving, onBack }: {
  exam: ExamLab;
  saving: ExamSaving;
  leaving: boolean;
  onBack: () => void;
}) {
  const name = exam.student.full_name || exam.student.email;
  return (
    <div data-exam-question className={"space-y-4 p-4" + (exam.running && exam.lock_copy ? " select-none [&_input]:select-text" : "")}>
      <div>
        <h2 className="text-sm font-semibold text-fg">{exam.exam_title}</h2>
        <p className="text-[11px] text-fg-muted">
          Question {exam.position} of {exam.question_count}{!exam.is_mine && ` · ${name}`}
        </p>
      </div>

      {saving.closed ? (
        <p role="alert" className="rounded-lg border border-danger/30 bg-danger/5 px-3 py-2 text-xs text-danger">
          {saving.closed} What was saved before counts.
        </p>
      ) : exam.editable ? (
        <div className="rounded-lg border border-line bg-surface px-3 py-2 text-xs" aria-live="polite">
          {saving.state === "offline" ? (
            <p className="flex items-center gap-1.5 font-medium text-danger">
              <CloudOff size={13} aria-hidden="true" /> Not saved, trying again
            </p>
          ) : saving.state === "saving" ? (
            <p className="flex items-center gap-1.5 text-fg-muted">
              <LoaderCircle size={13} className="animate-spin" aria-hidden="true" /> Saving
            </p>
          ) : (
            <p className="flex items-center gap-1.5 text-ok">
              <Check size={13} aria-hidden="true" /> {saving.savedAt ? `Saved ${formatWhen(saving.savedAt)}` : "Nothing to save yet"}
            </p>
          )}
          <p className="mt-1 text-[11px] text-fg-muted">
            Your work is saved by itself while the lab is open, running configurations included.
          </p>
        </div>
      ) : (
        <p className="rounded-lg border border-line bg-overlay px-3 py-2 text-xs text-fg-muted">
          This lab has been handed in. You can run it and look around, but changes aren&apos;t kept.
        </p>
      )}

      <Markdown>{exam.prompt}</Markdown>
      <DiagramView diagram={exam.diagram} />
      <PacketCapture from={attemptCaptureHref(exam.attempt_id, exam)} />
      <Exhibit text={exam.exhibit} />

      <Button size="sm" data-ripple loading={leaving} onClick={onBack} className="w-full justify-center">
        <ArrowLeft size={13} aria-hidden="true" /> Back to the exam
      </Button>
      {exam.editable && !saving.closed && (
        <p className="text-[11px] text-fg-muted">
          {exam.one_way
            ? "You can open the lab again until you go on to the next question. "
            : "You can open the lab again until you submit the exam. "}
          To start over from the original lab, go back to the exam first.
        </p>
      )}
    </div>
  );
}
