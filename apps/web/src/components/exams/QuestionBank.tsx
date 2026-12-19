"use client";

/**
 * /questions — the question bank (instructors and administrators).
 *
 * Your own questions and the ones other instructors share.  Only published
 * questions can be used in an exam.  Select several to publish, share,
 * archive or delete them together.  A colleague can be asked to review a
 * draft; their notification opens it here (``?question=<id>``).
 *
 * The filters live in the address, so going back to the bank, or sending
 * somebody the link, shows the same list.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  CheckCircle2, ChevronLeft, ChevronRight, ClipboardCheck, Download, FileQuestion, FileUp, Plus, Trash2, X,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { useAuth } from "@/lib/auth-context";
import {
  bulkQuestions, countQuestions, downloadQuestions, duplicateQuestion, getBlueprints, getQuestion, listQuestions, listTopics, plural, questionQuery,
  type Blueprint, type BulkAction, type Question, type QuestionCounts, type QuestionFilters as Filters, type QuestionStatus,
} from "@/lib/exams-api";
import { errorText } from "@/lib/users-api";
import { DownloadQuestions } from "./DownloadQuestions";
import { QuestionEditor } from "./QuestionEditor";
import { QuestionFilters } from "./QuestionFilters";
import { QuestionImport } from "./QuestionImport";
import { QuestionReview } from "./QuestionReview";
import { QuestionRow } from "./QuestionRow";

const PAGE_SIZE = 25;

const DONE: Record<BulkAction, string> = {
  publish: "published", draft: "moved to drafts", archive: "archived",
  share: "shared", unshare: "no longer shared", delete: "deleted",
};
const BULK: [BulkAction, string][] = [
  ["publish", "Publish"], ["draft", "Move to drafts"], ["share", "Share"], ["unshare", "Stop sharing"], ["archive", "Archive"], ["delete", "Delete"],
];
const STATUS_TABS: ["" | QuestionStatus, string][] = [
  ["", "All"], ["published", "Published"], ["draft", "Drafts"], ["review", "In review"], ["archived", "Archived"],
];
const IN_ADDRESS = ["search", "status", "kind", "difficulty", "track", "domain", "topic", "owner"] as const;

export function QuestionBank() {
  const { user } = useAuth();
  const confirm = useConfirm();
  const address = useSearchParams();
  const linked = address.get("question");
  const filters = useMemo<Filters>(() => ({
    ...Object.fromEntries(IN_ADDRESS.flatMap((name) => (address.get(name) ? [[name, address.get(name)]] : []))),
    page: Math.max(1, Math.floor(Number(address.get("page"))) || 1),
  }), [address]);
  const [data, setData] = useState<{ count: number; results: Question[] } | null>(null);
  const [counts, setCounts] = useState<QuestionCounts | null>(null);
  const [loading, setLoading] = useState(false);
  const [blueprints, setBlueprints] = useState<Blueprint[]>([]);
  const [topics, setTopics] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [opened, setOpened] = useState<string | null>(null);
  const [editing, setEditing] = useState<Question | "new" | null>(null);
  const [importing, setImporting] = useState(false);
  const [downloading, setDownloading] = useState<"selected" | "all" | null>(null);
  const [reviewing, setReviewing] = useState<Question | null>(null);
  // How many questions wait for this user's review.
  const [waiting, setWaiting] = useState(0);
  const router = useRouter();
  const pathname = usePathname();
  const [busy, setBusy] = useState(false);

  const changeFilters = useCallback((next: Filters) => {
    const query = questionQuery({ ...next, page: (next.page ?? 1) > 1 ? next.page : undefined });
    window.history.replaceState(null, "", query ? `${pathname}?${query}` : pathname);
    setSelected(new Set());
  }, [pathname]);

  const latest = useRef(0);
  const load = useCallback(async () => {
    const turn = ++latest.current;
    setLoading(true);
    try {
      const [questions, n, t, mine] = await Promise.all([
        listQuestions({ ...filters, page_size: PAGE_SIZE }), countQuestions(filters), listTopics(),
        listQuestions({ owner: "review", page_size: 1 }),
      ]);
      // The filters changed again in the meantime.
      if (turn !== latest.current) return;
      setData(questions);
      setCounts(n);
      setWaiting(mine.count);
      setTopics(t.map((x) => x.topic));
      setError(null);
    } catch (err) {
      if (turn !== latest.current) return;
      // The last question of the last page was removed.
      if ((filters.page ?? 1) > 1) changeFilters({ ...filters, page: 1 });
      else setError(errorText(err));
    } finally {
      if (turn === latest.current) setLoading(false);
    }
  }, [filters, changeFilters]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => { getBlueprints().then(setBlueprints).catch(() => undefined); }, []);

  // From a notification.
  useEffect(() => {
    if (!linked) return;
    getQuestion(linked).then(setReviewing)
      .catch(() => setError("That question isn't there any more, or it is no longer waiting for you."));
    router.replace(pathname);
  }, [linked, router, pathname]);

  if (user?.role === "student") {
    return <p className="py-16 text-center text-sm text-fg-muted">Only instructors can open the question bank.</p>;
  }

  function turnTo(page: number) {
    changeFilters({ ...filters, page });
    document.getElementById("main-content")?.scrollTo({ top: 0 });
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
  const total = data?.count ?? 0;
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  const page = filters.page ?? 1;
  const filtering = Object.entries(filters).some(([k, v]) => k !== "page" && v);
  const allSelected = rows.length > 0 && rows.every((q) => selected.has(q.id));

  return (
    <div className="mx-auto max-w-6xl space-y-4">
      <header className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <div className="flex-1">
          <h1 className="text-xl font-semibold text-fg">Question bank</h1>
          <p className="text-xs text-fg-muted">Write questions here, then use them in any of your courses&apos; exams.</p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" data-ripple onClick={() => setImporting(true)}>
            <FileUp size={13} aria-hidden="true" /> Import
          </Button>
          <Button size="sm" variant="secondary" data-ripple disabled={!total} onClick={() => setDownloading("all")}>
            <Download size={13} aria-hidden="true" /> Download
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
        <div role="group" aria-label="Status" className="flex gap-1 overflow-x-auto border-b border-line px-2 [scrollbar-width:none]">
          {STATUS_TABS.map(([status, label]) => {
            const on = (filters.status ?? "") === status;
            return (
              <button key={status} type="button" aria-pressed={on} data-ripple onClick={() => changeFilters({ ...filters, status, page: 1 })}
                className={"flex shrink-0 items-center gap-1.5 px-3 py-2.5 text-sm transition-colors " + (on ? "font-semibold text-fg" : "text-fg-muted hover:text-fg")}>
                {label}
                {counts && (
                  <span className={"rounded-full px-1.5 py-px text-[11px] font-medium tabular-nums " + (on ? "bg-accent-subtle text-accent" : "bg-overlay text-fg-muted")}>
                    {counts[status || "all"]}
                  </span>
                )}
                {on && <span className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-accent" aria-hidden="true" />}
              </button>
            );
          })}
        </div>
        <div className="border-b border-line p-3">
          <QuestionFilters filters={filters} onChange={changeFilters} blueprints={blueprints} topics={topics} withReview />
        </div>

        {rows.length > 0 && (
          // Stays in sight while questions are selected, however far down the list.
          <div className={"flex min-h-11 flex-wrap items-center gap-x-3 gap-y-2 border-b border-line px-4 py-1.5 text-xs " +
            (selected.size ? "sticky -top-6 z-10 bg-accent-subtle text-fg" : "bg-surface text-fg-muted")}>
            <label className="flex items-center gap-3">
              <input type="checkbox" checked={allSelected} aria-label="Select every question on this page"
                ref={(box) => { if (box) box.indeterminate = selected.size > 0 && !allSelected; }}
                onChange={() => setSelected(allSelected ? new Set() : new Set(rows.map((q) => q.id)))} />
              <span aria-live="polite">{selected.size ? `${selected.size} selected` : plural(total, "question")}</span>
            </label>
            {selected.size > 0 && (
              <div className="flex flex-wrap gap-1 sm:ml-auto">
                <button type="button" data-ripple onClick={() => setDownloading("selected")}
                  className="rounded-md border border-line bg-panel px-2 py-1 font-medium text-fg hover:bg-overlay">
                  Download
                </button>
                {BULK.map(([action, label]) => (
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
              {filtering ? "Try another search, or fewer filters." : "Write your first question, or import a CSV file. The import window has a sample with CCNA starter questions."}
            </p>
            <div className="mt-4 flex justify-center gap-2">
              {filtering ? (
                <Button size="sm" variant="secondary" data-ripple onClick={() => changeFilters({})}>Clear filters</Button>
              ) : (
                <>
                  <Button size="sm" variant="secondary" data-ripple onClick={() => setImporting(true)}>Import</Button>
                  <Button size="sm" data-ripple onClick={() => setEditing("new")}>New question</Button>
                </>
              )}
            </div>
          </div>
        ) : (
          <ul className={"divide-y divide-line transition-opacity " + (loading ? "opacity-50" : "")} aria-busy={loading}>
            {rows.map((q) => (
              <QuestionRow key={q.id} question={q} userId={user?.id} selected={selected.has(q.id)} open={opened === q.id}
                domain={blueprints.find((b) => b.id === q.track)?.domains.find((d) => d.id === q.domain)?.name}
                onSelect={() => setSelected((s) => {
                  const next = new Set(s);
                  if (!next.delete(q.id)) next.add(q.id);
                  return next;
                })}
                onToggle={() => setOpened(opened === q.id ? null : q.id)}
                onReview={() => setReviewing(q)} onEdit={() => setEditing(q)} onCopy={() => void copy(q)}
                onDelete={() => void bulk("delete", [q.id])} onArchive={() => void bulk("archive", [q.id])} />
            ))}
          </ul>
        )}

        {pages > 1 && (
          <nav aria-label="Pages" className="flex items-center justify-between border-t border-line px-4 py-2 text-xs text-fg-muted">
            <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => turnTo(page - 1)}>
              <ChevronLeft size={13} aria-hidden="true" /> Previous
            </Button>
            <span className="tabular-nums">
              {(page - 1) * PAGE_SIZE + 1}–{Math.min(page * PAGE_SIZE, total)} of {total}
            </span>
            <Button size="sm" variant="ghost" disabled={page >= pages} onClick={() => turnTo(page + 1)}>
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
      {downloading && (
        <DownloadQuestions name="question-bank" onClose={() => setDownloading(null)}
          count={downloading === "selected" ? selected.size : total}
          what={downloading === "selected" ? "The questions you selected."
            : filtering ? "Every question the filters show, on all pages." : "Every question you can see in the bank."}
          download={(format, answers) => downloadQuestions(filters, downloading === "selected" ? [...selected] : [], format, answers)} />
      )}
      {importing && (
        <QuestionImport onClose={() => setImporting(false)}
          onImported={({ counts }) => { setImporting(false); setNotice(`${plural(counts.add, "question")} imported.`); void load(); }} />
      )}
    </div>
  );
}
