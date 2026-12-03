"use client";

/**
 * Lab dashboard: the signed-in user's own labs (copies they made included),
 * shown as tiles or as a table, with a name/description filter.
 *
 * Open loads a lab into the workspace; Share makes it visible to every
 * signed-in user (who can open it and make their own copy), Unshare makes
 * it private again; Delete removes it after confirmation.  A copy names the
 * lab it came from.  The chosen view is remembered per browser.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  CopyPlus, FolderOpen, Globe, LayoutGrid, List, Lock, Network, Plus, Search, Trash2, Users,
} from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import {
  deleteLab, labErrorText, listLabs, setLabVisibility, type LabSummary,
} from "@/lib/lab-api";

type View = "tiles" | "list";
const VIEW_KEY = "netlab_labs_view";

export function formatUpdated(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

export function copiesText(n: number) {
  return n === 1 ? "1 copy" : `${n} copies`;
}

function plural(n: number, word: string) {
  return `${n} ${word}${n === 1 ? "" : "s"}`;
}

export function MyLabsSection() {
  const confirm = useConfirm();
  const [labs, setLabs] = useState<LabSummary[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [sharingId, setSharingId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [view, setView] = useState<View>("tiles");

  // Restore the remembered view after mount (avoids an SSR mismatch).
  useEffect(() => {
    try {
      const v = localStorage.getItem(VIEW_KEY);
      if (v === "tiles" || v === "list") setView(v);
    } catch { /* storage unavailable: keep the default */ }
  }, []);

  function changeView(v: View) {
    setView(v);
    try { localStorage.setItem(VIEW_KEY, v); } catch { /* ignore */ }
  }

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      setLabs(await listLabs());
    } catch (err) {
      setError(labErrorText(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  async function remove(lab: LabSummary) {
    const ok = await confirm({
      tone: "danger",
      title: `Delete "${lab.name}"?`,
      message: <>The lab and its saved device configurations are removed for good. This can&apos;t be undone.
        {lab.copy_count > 0 && <> The {copiesText(lab.copy_count)} other people made stay with them.</>}</>,
      confirmLabel: "Delete lab",
      from: { label: "Lab", icon: Network },
      to: { label: "Deleted", icon: Trash2 },
      details: [
        { label: "Topology", value: `${plural(lab.device_count, "device")}, ${plural(lab.link_count, "link")}` },
        { label: "Sharing", value: lab.visibility === "public" ? `Shared · ${copiesText(lab.copy_count)}` : "Private" },
      ],
      log: `%LAB-3-DELETE: ${lab.name} will be removed`,
    });
    if (!ok) return;
    setDeletingId(lab.id);
    try {
      await deleteLab(lab.id);
      setLabs((list) => list.filter((l) => l.id !== lab.id));
    } catch (err) {
      setError(`Could not delete "${lab.name}": ${labErrorText(err)}`);
    } finally {
      setDeletingId(null);
    }
  }

  async function toggleShare(lab: LabSummary) {
    const next = lab.visibility === "public" ? "private" : "public";
    if (next === "private" && lab.copy_count > 0 && !(await confirm({
      tone: "accent",
      title: `Unshare "${lab.name}"?`,
      message: <>Nobody else will be able to open it or make new copies.
        The {copiesText(lab.copy_count)} already made stay with their owners.</>,
      confirmLabel: "Unshare",
      from: { label: "Your lab", icon: Network },
      to: { label: "Everyone", icon: Users },
      details: [{ label: "Copies made", value: lab.copy_count }],
      log: "%LAB-5-UNSHARE: Shared link going down",
    }))) return;
    setSharingId(lab.id);
    setError(null);
    try {
      const saved = await setLabVisibility(lab.id, next);
      setLabs((list) => list.map((l) => (l.id === lab.id ? { ...l, visibility: saved.visibility } : l)));
    } catch (err) {
      setError(`Could not ${next === "public" ? "share" : "unshare"} "${lab.name}": ${labErrorText(err)}`);
    } finally {
      setSharingId(null);
    }
  }

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    const list = q
      ? labs.filter((l) => l.name.toLowerCase().includes(q) || l.description.toLowerCase().includes(q))
      : labs;
    return [...list].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  }, [labs, query]);

  return (
    <section aria-labelledby="my-labs-heading" className="space-y-3">
      {/* Toolbar */}
      <div className="flex flex-wrap items-center gap-2">
        <h2 id="my-labs-heading" className="mr-2 text-sm font-semibold text-fg">
          My labs
          {!loading && <span className="ml-1.5 font-normal text-fg-subtle">{labs.length}</span>}
        </h2>
        <div className="relative min-w-[12rem] flex-1 sm:max-w-xs">
          <Search size={13} aria-hidden="true"
            className="pointer-events-none absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" />
          <input
            type="search" value={query} onChange={(e) => setQuery(e.target.value)}
            placeholder="Filter labs" aria-label="Filter labs by name or description"
            className="h-8 w-full rounded-md border border-line bg-panel pl-8 pr-2 text-xs text-fg placeholder:text-fg-subtle focus:border-accent focus:outline-none"
          />
        </div>
        <div className="ml-auto flex rounded-md border border-line p-0.5" role="group" aria-label="View">
          <ViewButton active={view === "tiles"} onClick={() => changeView("tiles")} icon={LayoutGrid} label="Tiles" />
          <ViewButton active={view === "list"} onClick={() => changeView("list")} icon={List} label="List" />
        </div>
      </div>

      {error && (
        <p role="alert" className="text-xs text-danger">
          {error}{" "}
          <button className="underline" onClick={() => void load()}>Retry</button>
        </p>
      )}

      {loading ? (
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-32 animate-pulse rounded-md border border-line bg-overlay" />
          ))}
        </div>
      ) : labs.length === 0 && !error ? (
        <div className="rounded-md border border-dashed border-line px-6 py-10 text-center">
          <p className="text-sm text-fg">No labs yet</p>
          <p className="mt-1 text-xs text-fg-muted">
            Create a lab, add devices, cable them and click Save. It will appear here.
          </p>
          <Link href="/labs/workspace?new=1" className="mt-4 inline-block">
            <Button size="sm"><Plus size={12} aria-hidden="true" /> New lab</Button>
          </Link>
        </div>
      ) : shown.length === 0 ? (
        <p className="py-6 text-center text-xs text-fg-muted">
          No labs match &ldquo;{query}&rdquo;.
        </p>
      ) : view === "tiles" ? (
        <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {shown.map((lab) => (
            <li key={lab.id}>
              <LabTile lab={lab} deleting={deletingId === lab.id} onDelete={() => void remove(lab)}
                sharing={sharingId === lab.id} onToggleShare={() => void toggleShare(lab)} />
            </li>
          ))}
        </ul>
      ) : (
        <LabTable labs={shown} deletingId={deletingId} onDelete={(l) => void remove(l)}
          sharingId={sharingId} onToggleShare={(l) => void toggleShare(l)} />
      )}
    </section>
  );
}

function ViewButton({ active, onClick, icon: Icon, label }: {
  active: boolean; onClick: () => void; icon: React.ElementType; label: string;
}) {
  return (
    <button onClick={onClick} aria-pressed={active} title={label}
      className={"flex h-7 items-center gap-1 rounded px-2 text-xs " +
        (active ? "bg-overlay font-medium text-fg"
                : "text-fg-subtle hover:text-fg")}>
      <Icon size={13} aria-hidden="true" />
      <span className="hidden sm:inline">{label}</span>
    </button>
  );
}

/** "Shared" badge for a shared lab; nothing for a private one. */
export function SharedBadge({ lab }: { lab: Pick<LabSummary, "visibility"> }) {
  if (lab.visibility !== "public") return null;
  return (
    <Badge variant="success" className="shrink-0">
      <Globe size={10} aria-hidden="true" className="mr-0.5" />Shared
    </Badge>
  );
}

/** "Copy of <lab> by <owner>", linking to the source while it can be opened. */
export function CopiedFrom({ lab }: { lab: Pick<LabSummary, "parent"> }) {
  const parent = lab.parent;
  if (!parent) return null;
  return (
    <p className="flex min-w-0 items-center gap-1 text-[11px] text-fg-subtle">
      <CopyPlus size={11} aria-hidden="true" className="shrink-0" />
      <span className="truncate">
        Copy of{" "}
        {parent.available ? (
          <Link href={`/labs/workspace?lab=${parent.id}`} className="text-fg-muted hover:text-accent hover:underline">
            {parent.name}
          </Link>
        ) : (
          <span className="text-fg-muted" title="No longer shared">{parent.name}</span>
        )}
        {" "}by {parent.owner_name}
      </span>
    </p>
  );
}

function ShareButton({ lab, sharing, onToggle, iconOnly = false }: {
  lab: LabSummary; sharing: boolean; onToggle: () => void; iconOnly?: boolean;
}) {
  const shared = lab.visibility === "public";
  const label = sharing ? (shared ? "Unsharing…" : "Sharing…") : shared ? "Unshare" : "Share";
  return (
    <Button size="sm" variant="ghost" onClick={onToggle} disabled={sharing}
      aria-label={`${shared ? "Unshare" : "Share"} ${lab.name}`}
      title={shared
        ? "Make private: only you can open it"
        : "Share: every signed-in user can open it and make their own copy"}>
      {shared ? <Lock size={12} aria-hidden="true" /> : <Globe size={12} aria-hidden="true" />}
      {!iconOnly && <span className="sr-only sm:not-sr-only">{label}</span>}
    </Button>
  );
}

function LabTile({ lab, deleting, onDelete, sharing, onToggleShare }: {
  lab: LabSummary; deleting: boolean; onDelete: () => void; sharing: boolean; onToggleShare: () => void;
}) {
  return (
    <article className="group flex h-full flex-col rounded-md border border-line bg-panel transition-colors hover:border-accent">
      <Link href={`/labs/workspace?lab=${lab.id}`} className="block flex-1 px-4 pb-2 pt-3">
        <div className="flex items-center gap-2">
          <h3 className="min-w-0 flex-1 truncate text-sm font-semibold text-fg" title={lab.name}>{lab.name}</h3>
          <SharedBadge lab={lab} />
        </div>
        <p className="mt-1 line-clamp-2 min-h-[2rem] text-xs text-fg-muted">
          {lab.description || <span className="text-fg-subtle">No description</span>}
        </p>
        <dl className="mt-3 grid grid-cols-3 gap-x-3 text-xs">
          <div>
            <dt className="text-[10px] uppercase tracking-wide text-fg-subtle">Nodes</dt>
            <dd className="font-mono text-fg">{lab.device_count}</dd>
          </div>
          <div>
            <dt className="text-[10px] uppercase tracking-wide text-fg-subtle">Links</dt>
            <dd className="font-mono text-fg">{lab.link_count}</dd>
          </div>
          {(lab.visibility === "public" || lab.copy_count > 0) && (
            <div>
              <dt className="text-[10px] uppercase tracking-wide text-fg-subtle">Copies</dt>
              <dd className="font-mono text-fg">{lab.copy_count}</dd>
            </div>
          )}
        </dl>
      </Link>
      {lab.parent && <div className="px-4 pb-2"><CopiedFrom lab={lab} /></div>}
      <div className="flex items-center gap-1 border-t border-line px-2 py-1.5">
        <span className="ml-2 mr-auto truncate text-[11px] text-fg-subtle">
          Modified {formatUpdated(lab.updated_at)}
        </span>
        <Link href={`/labs/workspace?lab=${lab.id}`}>
          <Button size="sm" variant="ghost" aria-label={`Open ${lab.name}`}>
            <FolderOpen size={12} aria-hidden="true" />
          </Button>
        </Link>
        <ShareButton lab={lab} sharing={sharing} onToggle={onToggleShare} />
        <Button size="sm" variant="ghost" onClick={onDelete} disabled={deleting} aria-label={`Delete ${lab.name}`}
          title="Delete">
          <Trash2 size={12} aria-hidden="true" />
          {deleting && <span>Deleting…</span>}
        </Button>
      </div>
    </article>
  );
}

function LabTable({ labs, deletingId, onDelete, sharingId, onToggleShare }: {
  labs: LabSummary[]; deletingId: string | null; onDelete: (l: LabSummary) => void;
  sharingId: string | null; onToggleShare: (l: LabSummary) => void;
}) {
  return (
    <div className="overflow-x-auto rounded-md border border-line bg-panel">
      <table className="w-full min-w-[36rem] text-left text-xs">
        <thead className="bg-overlay text-[10px] uppercase tracking-wide text-fg-subtle">
          <tr>
            <th className="px-4 py-2 font-semibold">Name</th>
            <th className="px-4 py-2 font-semibold">Description</th>
            <th className="px-3 py-2 font-semibold">Sharing</th>
            <th className="px-3 py-2 text-right font-semibold">Nodes</th>
            <th className="px-3 py-2 text-right font-semibold">Links</th>
            <th className="px-4 py-2 font-semibold">Modified</th>
            <th className="px-2 py-2"><span className="sr-only">Actions</span></th>
          </tr>
        </thead>
        <tbody>
          {labs.map((lab) => (
            <tr key={lab.id} className="border-t border-line hover:bg-overlay">
              <td className="max-w-[14rem] px-4 py-2">
                <Link href={`/labs/workspace?lab=${lab.id}`}
                  className="block truncate font-medium text-fg hover:text-accent hover:underline">
                  {lab.name}
                </Link>
                <CopiedFrom lab={lab} />
              </td>
              <td className="max-w-[18rem] truncate px-4 py-2 text-fg-muted">{lab.description || "—"}</td>
              <td className="whitespace-nowrap px-3 py-2">
                {lab.visibility === "public"
                  ? <span className="text-ok">Shared · {copiesText(lab.copy_count)}</span>
                  : <span className="text-fg-subtle">Private</span>}
              </td>
              <td className="px-3 py-2 text-right font-mono">{lab.device_count}</td>
              <td className="px-3 py-2 text-right font-mono">{lab.link_count}</td>
              <td className="whitespace-nowrap px-4 py-2 text-fg-subtle">{formatUpdated(lab.updated_at)}</td>
              <td className="whitespace-nowrap px-2 py-1 text-right">
                <Link href={`/labs/workspace?lab=${lab.id}`}>
                  <Button size="sm" variant="ghost" aria-label={`Open ${lab.name}`}><FolderOpen size={12} aria-hidden="true" /></Button>
                </Link>
                <ShareButton lab={lab} sharing={sharingId === lab.id} onToggle={() => onToggleShare(lab)} iconOnly />
                <Button size="sm" variant="ghost" onClick={() => onDelete(lab)} disabled={deletingId === lab.id}
                  aria-label={`Delete ${lab.name}`}>
                  <Trash2 size={12} aria-hidden="true" />
                </Button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <p className="border-t border-line px-4 py-1.5 text-[11px] text-fg-subtle">
        {plural(labs.length, "lab")}
      </p>
    </div>
  );
}
