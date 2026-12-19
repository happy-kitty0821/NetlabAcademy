"use client";

/** One question in the bank's list; opening it shows the question as students get it, with its answers. */

import {
  Archive, ArrowLeftRight, Calculator, ChevronDown, CircleDot, ClipboardCheck, Copy, Image as ImageIcon, ListChecks, ListOrdered, Network,
  Pencil, Scale, Share2, TextCursorInput, ToggleLeft, Trash2, type LucideIcon,
} from "lucide-react";
import { DIFFICULTY_LABEL, KIND_LABEL, plainText, plural, type Difficulty, type Question, type QuestionKind } from "@/lib/exams-api";
import { BankQuestion } from "./BankQuestion";

const KIND_ICON: Record<QuestionKind, LucideIcon> = {
  single: CircleDot, multiple: ListChecks, true_false: ToggleLeft, match: ArrowLeftRight, order: ListOrdered,
  blank: TextCursorInput, subnet: Calculator, lab: Network, ai_answer: Scale,
};

/** Published is the normal state, so only the others are named. */
const STATUS = {
  draft: ["Draft", "border-warn/30 bg-warn/10 text-warn"],
  review: ["In review", "border-accent/25 bg-accent-subtle text-accent"],
  archived: ["Archived", "border-line bg-overlay text-fg-muted"],
} as const;

export function QuestionRow({ question: q, userId, domain, selected, open, onSelect, onToggle, onReview, onEdit, onCopy, onDelete, onArchive }: {
  question: Question;
  userId?: string;
  /** The name of its certification domain. */
  domain?: string;
  selected: boolean;
  open: boolean;
  onSelect: () => void;
  onToggle: () => void;
  onReview: () => void;
  onEdit: () => void;
  onCopy: () => void;
  onDelete: () => void;
  onArchive: () => void;
}) {
  const Icon = KIND_ICON[q.kind];
  const title = plainText(q.prompt);
  const actions: { label: string; icon: LucideIcon; run: () => void; tone?: string }[] = [
    ...(q.can_review || (q.can_edit && (q.status === "draft" || q.status === "review"))
      ? [{
        label: q.can_review ? "Review" : q.status === "review" || q.reviews.length ? "See the review" : "Ask for a review",
        icon: ClipboardCheck, run: onReview, tone: q.can_review ? "text-warn" : undefined,
      }] : []),
    ...(q.can_edit ? [{ label: "Edit", icon: Pencil, run: onEdit }] : []),
    { label: "Make a copy", icon: Copy, run: onCopy },
    ...(q.can_edit && q.exam_count === 0 ? [{ label: "Delete", icon: Trash2, run: onDelete }] : []),
    ...(q.can_edit && q.exam_count > 0 && q.status !== "archived" ? [{ label: "Archive", icon: Archive, run: onArchive }] : []),
  ];

  return (
    <li className={selected ? "bg-accent-subtle/30" : undefined}>
      <div className="flex items-start gap-3 px-4 py-3">
        <input type="checkbox" className="mt-2.5 shrink-0" aria-label={`Select: ${title.slice(0, 60)}`} checked={selected} onChange={onSelect} />
        <button type="button" aria-expanded={open} onClick={onToggle} className="group flex min-w-0 flex-1 items-start gap-3 text-left">
          <span title={KIND_LABEL[q.kind]}
            className="hidden size-8 shrink-0 items-center justify-center rounded-lg bg-overlay text-fg-muted group-hover:bg-accent-subtle group-hover:text-accent sm:inline-flex">
            <Icon size={15} aria-hidden="true" />
          </span>
          <span className="min-w-0 flex-1">
            <span className={"text-sm font-medium text-fg group-hover:text-accent " + (open ? "" : "line-clamp-2")}>{title}</span>
            <span className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[11px] text-fg-muted">
              {q.status !== "published" && (
                <span className={"rounded-full border px-2 py-px font-medium " + STATUS[q.status][1]}>{STATUS[q.status][0]}</span>
              )}
              {q.status === "draft" && q.reviews.at(-1)?.action === "returned" && (
                <span className="font-medium text-warn">Sent back with a comment</span>
              )}
              {q.status === "review" && !q.can_review && q.reviewer && <span>with {q.reviewer.full_name || q.reviewer.email}</span>}
              {q.topic && <span className="rounded bg-accent-subtle px-1.5 py-px font-medium text-accent">{q.topic}</span>}
              <span>{KIND_LABEL[q.kind]}</span>
              <DifficultyMark difficulty={q.difficulty} />
              {(q.exhibit || q.diagram || q.capture) && (
                <span className="inline-flex items-center gap-1">
                  <ImageIcon size={11} aria-hidden="true" /> {[q.exhibit && "Exhibit", q.diagram && "Diagram", q.capture && "Packet capture"].filter(Boolean).join(", ")}
                </span>
              )}
              {q.shared && (
                <span className="inline-flex items-center gap-1">
                  <Share2 size={10} aria-hidden="true" />
                  {q.author?.id === userId ? "Shared" : `Shared by ${q.author?.full_name || q.author?.email || "someone"}`}
                </span>
              )}
              {q.exam_count > 0 && <span>In {plural(q.exam_count, "exam")}</span>}
              {q.reviewed_by && <span>Reviewed by {q.reviewed_by.full_name || q.reviewed_by.email}</span>}
              {domain && <span className="max-w-full truncate">{domain}</span>}
            </span>
          </span>
          <ChevronDown size={15} aria-hidden="true"
            className={"mt-2 shrink-0 text-fg-subtle transition-transform sm:order-last " + (open ? "rotate-180" : "")} />
        </button>
        <div className="hidden w-28 shrink-0 items-center justify-end pt-0.5 sm:flex">
          {actions.map(({ label, icon: A, run, tone }) => (
            <button key={label} type="button" aria-label={label} title={label} data-ripple onClick={run}
              className={"rounded-md p-1.5 hover:bg-overlay hover:text-fg " + (tone ?? "text-fg-muted")}>
              <A size={14} aria-hidden="true" />
            </button>
          ))}
        </div>
      </div>
      {open && (
        <div className="settle-in border-t border-line bg-surface px-4 py-4 sm:pl-[5.5rem] sm:pr-6">
          {/* On a phone the row has no room for them. */}
          <div className="mb-4 flex flex-wrap gap-1.5 sm:hidden">
            {actions.map(({ label, icon: A, run }) => (
              <button key={label} type="button" data-ripple onClick={run}
                className="inline-flex items-center gap-1.5 rounded-md border border-line bg-panel px-2.5 py-1.5 text-xs font-medium text-fg hover:bg-overlay">
                <A size={13} aria-hidden="true" /> {label}
              </button>
            ))}
          </div>
          <div className="max-w-3xl"><BankQuestion question={q} /></div>
        </div>
      )}
    </li>
  );
}

const LEVEL: Record<Difficulty, number> = { easy: 1, medium: 2, hard: 3 };

/** The word with three bars, so a list can be scanned for it. */
function DifficultyMark({ difficulty }: { difficulty: Difficulty }) {
  return (
    <span className="inline-flex items-center gap-1">
      <span className="inline-flex items-end gap-px" aria-hidden="true">
        {[1, 2, 3].map((n) => (
          <span key={n} style={{ height: 3 + n * 2 }} className={"w-[3px] rounded-sm " + (n <= LEVEL[difficulty] ? "bg-fg-muted" : "bg-line")} />
        ))}
      </span>
      {DIFFICULTY_LABEL[difficulty]}
    </span>
  );
}
