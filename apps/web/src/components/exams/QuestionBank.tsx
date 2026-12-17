"use client";

/**
 * /questions — the question bank (instructors and administrators).
 *
 * Your own questions and the ones other instructors share.  Only published
 * questions can be used in an exam.  Select several to publish, share,
 * archive or delete them together.  A colleague can be asked to review a
 * draft; their notification opens it here (``?question=<id>``).
 */

import { useCallback, useEffect, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  Archive, CheckCircle2, ChevronDown, ChevronLeft, ChevronRight, ClipboardCheck, Copy, FileQuestion, FileUp, Pencil, Plus, Share2,
  Trash2, X,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { useAuth } from "@/lib/auth-context";
import {
  bulkQuestions, DIFFICULTY_LABEL, duplicateQuestion, getBlueprints, getQuestion, KIND_LABEL, listQuestions, listTopics, plainText, plural,
  type Blueprint, type BulkAction, type Question, type QuestionFilters as Filters,
} from "@/lib/exams-api";
import { errorText } from "@/lib/users-api";
import { BankQuestion } from "./BankQuestion";
import { QuestionEditor } from "./QuestionEditor";
import { QuestionFilters } from "./QuestionFilters";
import { QuestionImport } from "./QuestionImport";
import { QuestionReview } from "./QuestionReview";

const PAGE_SIZE = 25;

const DONE: Record<BulkAction, string> = {
  publish: "published", draft: "moved to drafts", archive: "archived",
  share: "shared", unshare: "no longer shared", delete: "deleted",
};

export function QuestionBank() {
  const { user } = useAuth();
  const confirm = useConfirm();
  const [filters, setFilters] = useState<Filters>({ page: 1 });
  const [data, setData] = useState<{ count: number; results: Question[] } | null>(null);
  const [blueprints, setBlueprints] = useState<Blueprint[]>([]);
  const [topics, setTopics] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [opened, setOpened] = useState<string | null>(null);
  const [editing, setEditing] = useState<Question | "new" | null>(null);
  const [importing, setImporting] = useState(false);
  const [reviewing, setReviewing] = useState<Question | null>(null);
  // How many questions wait for this user's review.
  const [waiting, setWaiting] = useState(0);
  const linked = useSearchParams().get("question");
  const router = useRouter();
  const pathname = usePathname();
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      const [questions, t, mine] = await Promise.all([
        listQuestions({ ...filters, page_size: PAGE_SIZE }), listTopics(), listQuestions({ owner: "review", page_size: 1 }),
      ]);
      setData(questions);
      setWaiting(mine.count);
      setTopics(t.map((x) => x.topic));
      setError(null);
    } catch (err) {
      // The last question of the last page was removed.
      if ((filters.page ?? 1) > 1) setFilters((f) => ({ ...f, page: 1 }));
      else setError(errorText(err));
    }
  }, [filters]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { getBlueprints().then(setBlueprints).catch(() => undefined); }, []);

  // From a notification.
  useEffect(() => {
    if (!linked) return;
    getQuestion(linked).then(setReviewing)
      .catch(() => setError("That question isn't there any more, or it is no longer waiting for you."));
    router.replace(pathname);
  }, [linked, router, pathname]);

  const changeFilters = useCallback((next: Filters) => { setFilters(next); setSelected(new Set()); }, []);

  if (user?.role === "student") {
    return <p className="py-16 text-center text-sm text-fg-muted">Only instructors can open the question bank.</p>;
  }

  async function bulk(action: BulkAction, ids = [...selected]) {
    if (action === "delete") {
      const ok = await confirm({
        title: `Delete ${plural(ids.length, "question")}?`,
        message: "This can't be undone. Questions an exam uses are kept; archive those instead.",
        confirmLabel: "Delete",
        tone: "danger",
        from: { label: "Bank", icon: FileQuestion },
        to: { label: "Deleted", icon: Trash2 },
      });
      if (!ok) return;
    }
    setBusy(true);
    setNotice(null);
    setError(null);
    try {
      const { updated, skipped } = await bulkQuestions(ids, action);
      setNotice(`${plural(updated, "question")} ${DONE[action]}.` + (skipped
        ? ` ${plural(skipped, "question")} left alone: ${action === "delete" ? "used in an exam, or not yours" : "not yours"}.` : ""));
      setSelected(new Set());
      await load();
    } catch (err) {
      setError(errorText(err));
    } finally {
      setBusy(false);
    }
  }

  async function copy(q: Question) {
    setError(null);
    try {
      setEditing(await duplicateQuestion(q.id));
      void load();
    } catch (err) {
      setError(errorText(err));
    }
  }

  const rows = data?.results ?? [];
  const pages = Math.max(1, Math.ceil((data?.count ?? 0) / PAGE_SIZE));
  const page = filters.page ?? 1;
  const filtering = Object.entries(filters).some(([k, v]) => k !== "page" && v);
  const allSelected = rows.length > 0 && rows.every((q) => selected.has(q.id));

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <div className="flex-1">
          <h1 className="text-xl font-semibold text-fg">Question bank</h1>
          <p className="text-xs text-fg-muted">Write questions here, then use them in any of your courses&apos; exams.</p>
        </div>
        <div className="flex gap-2">
          <Button size="sm" variant="secondary" data-ripple onClick={() => setImporting(true)}>
            <FileUp size={13} aria-hidden="true" /> Import
          </Button>
          <Button size="sm" data-ripple onClick={() => setEditing("new")}>
            <Plus size={13} aria-hidden="true" /> New question
          </Button>
        </div>
      </header>

      {notice && (
        <div role="status" className="flex items-center gap-2 rounded-lg border border-ok/30 bg-ok/5 px-3.5 py-2.5 text-sm text-ok">
          <CheckCircle2 size={15} className="shrink-0" aria-hidden="true" />
          <span className="flex-1">{notice}</span>
          <button onClick={() => setNotice(null)} aria-label="Dismiss" className="rounded p-0.5 hover:bg-overlay"><X size={13} /></button>
        </div>
      )}
      {waiting > 0 && filters.owner !== "review" && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border border-warn/30 bg-warn/5 px-3.5 py-2.5 text-sm text-fg">
          <ClipboardCheck size={15} className="shrink-0 text-warn" aria-hidden="true" />
          <span className="flex-1">{plural(waiting, "question")} {waiting === 1 ? "is" : "are"} waiting for your review.</span>
          <Button size="sm" variant="secondary" data-ripple onClick={() => changeFilters({ owner: "review", page: 1 })}>Show</Button>
        </div>
      )}
      {error && (
        <p role="alert" className="rounded-lg border border-danger/30 bg-danger/5 px-3.5 py-2.5 text-sm text-danger">
          {error} <button className="underline" onClick={() => void load()}>Retry</button>
        </p>
      )}

      <section className="rounded-xl border border-line bg-panel" aria-label="Questions">
        <div className="border-b border-line p-3">
          <QuestionFilters filters={filters} onChange={changeFilters} blueprints={blueprints} topics={topics} withStatus />
        </div>

        {rows.length > 0 && (
          <div className="flex min-h-11 flex-wrap items-center gap-2 border-b border-line bg-overlay/50 px-4 py-1.5 text-xs text-fg-muted">
            <label className="flex items-center gap-2">
              <input type="checkbox" checked={allSelected}
                onChange={() => setSelected(allSelected ? new Set() : new Set(rows.map((q) => q.id)))} />
              {selected.size ? `${selected.size} selected` : plural(data?.count ?? 0, "question")}
            </label>
            {selected.size > 0 && (
              <div className="flex flex-wrap gap-1 sm:ml-auto">
                {([["publish", "Publish"], ["share", "Share"], ["unshare", "Stop sharing"], ["archive", "Archive"], ["delete", "Delete"]] as const)
                  .map(([action, label]) => (
                    <button key={action} type="button" data-ripple disabled={busy} onClick={() => void bulk(action)}
                      className={"rounded-md border border-line bg-panel px-2 py-1 font-medium hover:bg-overlay disabled:opacity-50 " +
                        (action === "delete" ? "text-danger" : "text-fg")}>
                      {label}
                    </button>
                  ))}
              </div>
            )}
          </div>
        )}

        {data === null ? (
          <div className="space-y-2 p-4" aria-busy="true">
            {[0, 1, 2, 3].map((i) => <div key={i} className="h-14 animate-pulse rounded-lg bg-overlay" />)}
          </div>
        ) : rows.length === 0 ? (
          <div className="px-4 py-14 text-center">
            <FileQuestion size={22} className="mx-auto text-fg-subtle" aria-hidden="true" />
            <p className="mt-2 text-sm font-medium text-fg">{filtering ? "No questions match" : "No questions yet"}</p>
            <p className="mx-auto mt-1 max-w-sm text-xs text-fg-muted">
              {filtering ? "Try fewer filters." : "Write your first question, or import a CSV file. The import window has a sample with CCNA starter questions."}
            </p>
          </div>
        ) : (
          <ul className="divide-y divide-line">
            {rows.map((q) => {
              const open = opened === q.id;
              const domain = blueprints.find((b) => b.id === q.track)?.domains.find((d) => d.id === q.domain);
              return (
                <li key={q.id}>
                  <div className="flex items-start gap-3 px-4 py-3">
                    <input type="checkbox" className="mt-1" aria-label={`Select: ${q.prompt.slice(0, 60)}`} checked={selected.has(q.id)}
                      onChange={() => setSelected((s) => {
                        const next = new Set(s);
                        if (!next.delete(q.id)) next.add(q.id);
                        return next;
                      })} />
                    <button type="button" aria-expanded={open} onClick={() => setOpened(open ? null : q.id)} className="group min-w-0 flex-1 text-left">
                      <span className="line-clamp-2 text-sm font-medium text-fg group-hover:text-accent">{plainText(q.prompt)}</span>
                      <span className="mt-1 flex flex-wrap items-center gap-x-2 gap-y-1 text-[11px] text-fg-muted">
                        {q.status !== "published" && (
                          <span className={"rounded border px-1.5 text-[10px] font-semibold uppercase tracking-wide " +
                            (q.status === "draft" ? "border-warn/30 bg-warn/10 text-warn"
                              : q.status === "review" ? "border-accent/25 bg-accent-subtle text-accent"
                              : "border-line bg-overlay text-fg-muted")}>
                            {q.status === "review" ? "in review" : q.status}
                          </span>
                        )}
                        {q.status === "draft" && q.reviews.at(-1)?.action === "returned" && (
                          <span className="font-medium text-warn">Sent back with a comment</span>
                        )}
                        {q.status === "review" && !q.can_review && q.reviewer && <span>by {q.reviewer.full_name || q.reviewer.email}</span>}
                        {q.reviewed_by && <span>Reviewed by {q.reviewed_by.full_name || q.reviewed_by.email}</span>}
                        {q.topic && <span className="rounded bg-accent-subtle px-1.5 font-medium text-accent">{q.topic}</span>}
                        <span>{KIND_LABEL[q.kind]}</span>
                        <span>{DIFFICULTY_LABEL[q.difficulty]}</span>
                        {domain && <span className="truncate">{domain.name}</span>}
                        {q.exhibit && <span>Exhibit</span>}
                        {q.diagram && <span>Diagram</span>}
                        {q.shared && (
                          <span className="inline-flex items-center gap-1">
                            <Share2 size={10} aria-hidden="true" />
                            {q.author?.id === user?.id ? "Shared" : `Shared by ${q.author?.full_name || q.author?.email || "someone"}`}
                          </span>
                        )}
                        {q.exam_count > 0 && <span>In {plural(q.exam_count, "exam")}</span>}
                      </span>
                    </button>
                    <div className="flex shrink-0 items-center">
                      {(q.can_review || (q.can_edit && (q.status === "draft" || q.status === "review"))) && (
                        <RowButton label={q.can_review ? "Review" : q.status === "review" || q.reviews.length ? "See the review" : "Ask for a review"}
                          onClick={() => setReviewing(q)}>
                          <ClipboardCheck size={14} className={q.can_review ? "text-warn" : undefined} />
                        </RowButton>
                      )}
                      {q.can_edit && <RowButton label="Edit" onClick={() => setEditing(q)}><Pencil size={14} /></RowButton>}
                      <RowButton label="Make a copy" onClick={() => void copy(q)}><Copy size={14} /></RowButton>
                      {q.can_edit && q.exam_count === 0 && (
                        <RowButton label="Delete" onClick={() => void bulk("delete", [q.id])}><Trash2 size={14} /></RowButton>
                      )}
                      {q.can_edit && q.exam_count > 0 && q.status !== "archived" && (
                        <RowButton label="Archive" onClick={() => void bulk("archive", [q.id])}><Archive size={14} /></RowButton>
                      )}
                      <ChevronDown size={14} aria-hidden="true"
                        className={"ml-1 hidden text-fg-subtle transition-transform sm:block " + (open ? "rotate-180" : "")} />
                    </div>
                  </div>
                  {open && (
                    <div className="border-t border-line bg-surface px-4 py-4 sm:px-11">
                      <BankQuestion question={q} />
                    </div>
                  )}
                </li>
              );
            })}
          </ul>
        )}

        {pages > 1 && (
          <nav aria-label="Pages" className="flex items-center justify-between border-t border-line px-4 py-2 text-xs text-fg-muted">
            <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => changeFilters({ ...filters, page: page - 1 })}>
              <ChevronLeft size={13} aria-hidden="true" /> Previous
            </Button>
            <span className="tabular-nums">Page {page} of {pages}</span>
            <Button size="sm" variant="ghost" disabled={page >= pages} onClick={() => changeFilters({ ...filters, page: page + 1 })}>
              Next <ChevronRight size={13} aria-hidden="true" />
            </Button>
          </nav>
        )}
      </section>

      {editing && (
        <QuestionEditor key={editing === "new" ? "new" : editing.id} question={editing === "new" ? undefined : editing}
          blueprints={blueprints} topics={topics} onClose={() => setEditing(null)}
          onSaved={(q) => { setEditing(null); setNotice(q.status === "published" ? "Question published." : "Question saved."); void load(); }} />
      )}
      {reviewing && (
        <QuestionReview key={reviewing.id} question={reviewing} onClose={() => setReviewing(null)}
          onDone={(_, text) => { setReviewing(null); setNotice(text); void load(); }} />
      )}
      {importing && (
        <QuestionImport onClose={() => setImporting(false)}
          onImported={({ counts }) => { setImporting(false); setNotice(`${plural(counts.add, "question")} imported.`); void load(); }} />
      )}
    </div>
  );
}

function RowButton({ label, onClick, children }: { label: string; onClick: () => void; children: React.ReactNode }) {
  return (
    <button type="button" aria-label={label} title={label} data-ripple onClick={onClick}
      className="rounded-md p-1.5 text-fg-muted hover:bg-overlay hover:text-fg">
      {children}
    </button>
  );
}
