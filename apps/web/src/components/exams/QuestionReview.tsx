"use client";

/**
 * Having a question reviewed: the author asks a colleague, who approves it
 * (which publishes it) or sends it back with a comment.  Both see every step
 * so far.  An author who doesn't want a review publishes as before.
 */

import { useEffect, useState } from "react";
import { CheckCircle2, ClipboardCheck, CornerUpLeft, Send, Undo2 } from "lucide-react";
import { DialogFrame, FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { formatWhen } from "@/lib/assignments-api";
import type { CoursePerson } from "@/lib/courses-api";
import { listReviewers, reviewQuestion, type Question, type ReviewStep } from "@/lib/exams-api";
import { errorText, fieldErrors } from "@/lib/users-api";
import { BankQuestion } from "./BankQuestion";

const personName = (p: CoursePerson | null) => p?.full_name || p?.email || "Someone";

const STEP: Record<ReviewStep["action"], { icon: typeof Send; tone: string }> = {
  requested: { icon: Send, tone: "text-accent" },
  withdrawn: { icon: Undo2, tone: "text-fg-muted" },
  approved: { icon: CheckCircle2, tone: "text-ok" },
  returned: { icon: CornerUpLeft, tone: "text-warn" },
};

function stepText(step: ReviewStep): string {
  const by = personName(step.by);
  switch (step.action) {
    case "requested": return `${by} asked ${personName(step.reviewer)} for a review`;
    case "withdrawn": return `${by} took the request back`;
    case "approved": return `${by} approved it`;
    case "returned": return `${by} sent it back`;
  }
}

export function QuestionReview({ question, onDone, onClose }: {
  question: Question;
  /** The question after the step, and what to say about it. */
  onDone: (question: Question, notice: string) => void;
  onClose: () => void;
}) {
  const [people, setPeople] = useState<CoursePerson[]>([]);
  const [email, setEmail] = useState(question.reviewer?.email ?? "");
  const [comment, setComment] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const asking = question.can_edit && (question.status === "draft" || question.status === "review") && !question.can_review;
  const waiting = question.status === "review";

  useEffect(() => { if (asking) listReviewers().then(setPeople).catch(() => undefined); }, [asking]);

  async function step(action: "request" | "withdraw" | "approve" | "return", notice: string) {
    setErrors({});
    if (action === "request" && !email.trim()) return setErrors({ reviewer: "Say who should review it." });
    if (action === "return" && !comment.trim()) return setErrors({ comment: "Say what should change." });
    setBusy(true);
    try {
      onDone(await reviewQuestion(question.id, {
        action, comment,
        ...(action === "request" ? { reviewer: email.trim() } : {}),
        ...(action === "approve" || action === "return" ? { version: question.version } : {}),
      }), notice);
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(Object.keys(fields).length ? fields : { form: errorText(err) });
      setBusy(false);
    }
  }

  const button = "inline-flex items-center gap-1.5 rounded-md border px-3 py-1.5 text-xs font-semibold disabled:opacity-60 ";
  const plain = button + "border-line bg-surface text-fg hover:bg-overlay";
  const primary = button + "border-accent bg-accent text-white";
  const other = Object.entries(errors).filter(([k]) => k !== "reviewer" && k !== "comment").map(([, v]) => v).join(" ");

  return (
    <DialogFrame title={question.can_review ? "Review this question" : "Question review"} icon={ClipboardCheck} wide="xl" onClose={onClose}
      onSubmit={(e) => {
        e.preventDefault();
        if (question.can_review) void step("approve", "Question approved and published.");
        else if (asking) void step("request", "Sent for review.");
      }}
      submit={question.can_review ? (
        <>
          <button type="button" disabled={busy} data-ripple className={plain} onClick={() => void step("return", "Question sent back to its author.")}>
            <CornerUpLeft size={12} aria-hidden="true" /> Send back
          </button>
          <button type="submit" disabled={busy} data-ripple className={primary}>
            <CheckCircle2 size={12} aria-hidden="true" /> Approve and publish
          </button>
        </>
      ) : asking && (
        <>
          {waiting && (
            <button type="button" disabled={busy} data-ripple className={plain} onClick={() => void step("withdraw", "The question is a draft again.")}>
              <Undo2 size={12} aria-hidden="true" /> Take it back
            </button>
          )}
          <button type="submit" disabled={busy} data-ripple className={primary}>
            <Send size={12} aria-hidden="true" /> {waiting ? "Ask again" : "Ask for a review"}
          </button>
        </>
      )}>
      {question.can_review && (
        <p className="text-xs text-fg-muted">
          Written by {personName(question.author)}. Approving publishes it{question.shared ? " and shares it with other instructors" : ""}.
        </p>
      )}
      <div className="rounded-lg border border-line bg-surface p-4"><BankQuestion question={question} /></div>

      {question.reviews.length > 0 && (
        <section aria-label="Review so far">
          <h3 className={LABEL + " mb-1.5"}>Review so far</h3>
          <ul className="space-y-2">
            {question.reviews.map((r, i) => {
              const { icon: Icon, tone } = STEP[r.action];
              return (
                <li key={i} className="flex items-start gap-2 text-xs">
                  <Icon size={13} className={"mt-0.5 shrink-0 " + tone} aria-hidden="true" />
                  <div className="min-w-0 flex-1">
                    <p className="text-fg">
                      {stepText(r)} <span className="text-fg-subtle">{formatWhen(r.created_at)}</span>
                      {r.version !== question.version && <span className="text-fg-subtle"> · an earlier version</span>}
                    </p>
                    {r.comment && <p className="mt-0.5 whitespace-pre-wrap break-words rounded-md bg-overlay px-2.5 py-1.5 text-fg-muted">{r.comment}</p>}
                  </div>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      {asking && (
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Who should review it</span>
          <input type="email" value={email} onChange={(e) => setEmail(e.target.value)} list="question-reviewers" autoComplete="off"
            placeholder="An instructor's email address" className={FIELD} aria-invalid={errors.reviewer ? true : undefined} />
          <datalist id="question-reviewers">
            {people.map((p) => <option key={p.id} value={p.email}>{p.full_name}</option>)}
          </datalist>
          {errors.reviewer && <span role="alert" className="text-[11px] text-danger">{errors.reviewer}</span>}
        </label>
      )}
      {(asking || question.can_review) && (
        <label className="flex flex-col gap-1">
          <span className={LABEL}>Comment <span className="font-normal normal-case">{question.can_review ? "(needed to send it back)" : "(optional)"}</span></span>
          <textarea value={comment} onChange={(e) => setComment(e.target.value)} rows={3} maxLength={2000} className={FIELD + " resize-y"}
            placeholder={question.can_review ? "What is good, and what should change" : "What to look at"}
            aria-invalid={errors.comment ? true : undefined} />
          {errors.comment && <span role="alert" className="text-[11px] text-danger">{errors.comment}</span>}
        </label>
      )}
      {other && <p role="alert" className="text-xs text-danger">{other}</p>}
    </DialogFrame>
  );
}
