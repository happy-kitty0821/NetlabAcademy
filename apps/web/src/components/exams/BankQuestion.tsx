"use client";

import { checkLabel } from "@/lib/assignments-api";
import { asStudent, captureHref, plural, type ExamQuestion, type Question } from "@/lib/exams-api";
import { QuestionView } from "./QuestionView";

/** A question with its answers, as instructors see it. */
export function BankQuestion({ question: q }: { question: Question | ExamQuestion }) {
  return (
    <QuestionView {...asStudent(q)} exhibit={q.exhibit} diagram={q.diagram} capture={q.capture && captureHref(q.capture.id)}
      explanation={q.explanation} answer={[]}>
      {q.lab && (
        <div className="rounded-lg border border-line px-3.5 py-3 text-xs">
          <p className="text-fg">Starts from the lab <b>{q.lab.name}</b>, graded by {plural(q.checks.length, "check")}.</p>
          <ul className="mt-1 list-disc space-y-0.5 pl-4 text-fg-muted">
            {q.checks.map((c) => (
              <li key={c.id} className="break-words">{checkLabel(c, q.lab?.devices ?? [])} ({plural(c.points, "point")})</li>
            ))}
          </ul>
        </div>
      )}
    </QuestionView>
  );
}
