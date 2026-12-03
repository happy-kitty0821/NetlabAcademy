"use client";

/**
 * Lab dashboard: the signed-in user's own labs (copies they made included),
 * organised in folders like a file explorer, shown as tiles or as a table.
 *
 * - Folders nest; opening one shows what it holds, and the breadcrumbs
 *   ("My labs / Routing / OSPF") lead back up.  The open folder is in the
 *   URL (?folder=<id>), so Back and links work.
 * - Labs and folders move by drag and drop (onto a folder or a breadcrumb)
 *   or with Move.  A move can be undone from the notice that follows.
 * - Deleting a folder moves what it holds up a level; it never deletes labs.
 * - The filter searches every folder and shows where each match is.
 * - Open loads a lab into the workspace; Share makes it visible to every
 *   signed-in user (who can open it and make their own copy); Delete
 *   removes it after confirmation.  The chosen view is remembered.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import {
  ChevronRight, CopyPlus, Folder, FolderInput, FolderOpen, FolderPlus, FolderUp, Globe, Home,
  LayoutGrid, List, Lock, MoreHorizontal, Network, Pencil, Plus, Search, Trash2, Undo2, Users,
} from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { FolderNameDialog, MoveDialog } from "@/components/labs/folders/FolderDialogs";
import {
  createFolder, deleteFolder, deleteLab, labErrorText, listFolders, listLabs, moveLab,
  setLabVisibility, updateFolder, type LabFolder, type LabSummary,
} from "@/lib/lab-api";
import {
  childFolders, folderAndDescendants, folderPath, folderPathText, plural,
} from "@/lib/lab-folders";

type View = "tiles" | "list";
const VIEW_KEY = "netlab_labs_view";

export function formatUpdated(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    year: "numeric", month: "short", day: "numeric", hour: "2-digit", minute: "2-digit",
  });
}

/** "Dec 3" this year, "Dec 3, 2025" otherwise. */
function formatShortDate(iso: string): string {
  const d = new Date(iso);
  return d.toLocaleDateString(undefined, {
    month: "short", day: "numeric",
    ...(d.getFullYear() === new Date().getFullYear() ? {} : { year: "numeric" }),
  });
}

export function copiesText(n: number) {
  return plural(n, "copy", "copies");
}

/** What is being dragged. */
type Drag = { kind: "lab" | "folder"; id: string } | null;

type Dialog =
  | { kind: "newFolder" }
  | { kind: "rename"; folder: LabFolder }
  | { kind: "moveLab"; lab: LabSummary }
  | { kind: "moveFolder"; folder: LabFolder }
  | null;

interface Notice { text: string; undo?: () => Promise<void> }

const byName = (a: LabFolder, b: LabFolder) =>
  a.name.localeCompare(b.name, undefined, { sensitivity: "base" });

/** Props a draggable lab or folder gets. */
interface DragProps {
  draggable: boolean;
  onDragStart: (e: React.DragEvent) => void;
  onDragEnd: () => void;
}

/** Props a drop target gets (a folder or a breadcrumb). */
interface DropProps {
  onDragOver: (e: React.DragEvent) => void;
  onDragLeave: (e: React.DragEvent) => void;
  onDrop: (e: React.DragEvent) => void;
}

export function MyLabsSection() {
  const confirm = useConfirm();
  const [labs, setLabs] = useState<LabSummary[]>([]);
  const [folders, setFolders] = useState<LabFolder[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [sharingId, setSharingId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [view, setView] = useState<View>("tiles");
  const [current, setCurrent] = useState<string | null>(null);
  const [drag, setDrag] = useState<Drag>(null);
  const [dropTarget, setDropTarget] = useState<string | null>(null);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [dialogBusy, setDialogBusy] = useState(false);
  const [dialogError, setDialogError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);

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

  // The open folder lives in the URL: read it now and on Back/Forward.
  useEffect(() => {
    const read = () => setCurrent(new URLSearchParams(window.location.search).get("folder"));
    // Going Back/Forward to another folder leaves any search, as opening one does.
    const onPop = () => { read(); setQuery(""); };
    read();
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  const openFolder = useCallback((id: string | null) => {
    setCurrent(id);
    setQuery("");
    window.history.pushState(null, "", id ? `/labs?folder=${id}` : "/labs");
  }, []);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [labList, folderList] = await Promise.all([listLabs(), listFolders()]);
      setLabs(labList);
      setFolders(folderList);
    } catch (err) {
      setError(labErrorText(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  // Hide the move notice after a while.
  useEffect(() => {
    if (!notice) return;
    const t = setTimeout(() => setNotice(null), 7000);
    return () => clearTimeout(t);
  }, [notice]);

  const folderIds = useMemo(() => new Set(folders.map((f) => f.id)), [folders]);
  // A folder that no longer exists (deleted elsewhere, or a stale link) is the top.
  const here = current && folderIds.has(current) ? current : null;
  const labFolder = useCallback(
    (lab: LabSummary) => (lab.folder && folderIds.has(lab.folder) ? lab.folder : null),
    [folderIds],
  );

  const contents = useMemo(() => {
    const result = new Map<string, { labs: number; folders: number }>();
    for (const f of folders) result.set(f.id, { labs: 0, folders: 0 });
    for (const f of folders) if (f.parent) result.get(f.parent)!.folders++;
    for (const l of labs) { const f = labFolder(l); if (f) result.get(f)!.labs++; }
    return result;
  }, [folders, labs, labFolder]);

  const q = query.trim().toLowerCase();
  const searching = q !== "";
  const shownFolders = useMemo(() => (searching
    ? folders.filter((f) => f.name.toLowerCase().includes(q)).sort(byName)
    : childFolders(folders, here)), [folders, here, q, searching]);
  const shownLabs = useMemo(() => {
    const list = searching
      ? labs.filter((l) => l.name.toLowerCase().includes(q) || l.description.toLowerCase().includes(q))
      : labs.filter((l) => labFolder(l) === here);
    return [...list].sort((a, b) => b.updated_at.localeCompare(a.updated_at));
  }, [labs, here, q, searching, labFolder]);

  // ── Labs ──────────────────────────────────────────────────────────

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

  // ── Moving ────────────────────────────────────────────────────────

  /** Move a lab; throws on failure (the lab is put back). */
  async function moveLabTo(lab: LabSummary, folder: string | null) {
    const from = labFolder(lab);
    if (from === folder) return;
    const place = (to: string | null) =>
      setLabs((list) => list.map((l) => (l.id === lab.id ? { ...l, folder: to } : l)));
    place(folder);
    try {
      await moveLab(lab.id, folder);
    } catch (err) {
      place(from);
      throw err;
    }
    setNotice({
      text: `Moved "${lab.name}" to ${folderPathText(folders, folder)}`,
      undo: async () => { place(from); await moveLab(lab.id, from); },
    });
  }

  /** Move a folder; throws on failure. */
  async function moveFolderTo(folder: LabFolder, parent: string | null) {
    const from = folder.parent;
    if (from === parent) return;
    const saved = await updateFolder(folder.id, { parent });
    setFolders((list) => list.map((f) => (f.id === saved.id ? saved : f)));
    setNotice({
      text: `Moved "${folder.name}" to ${folderPathText(folders, parent)}`,
      undo: async () => {
        const back = await updateFolder(folder.id, { parent: from });
        setFolders((list) => list.map((f) => (f.id === back.id ? back : f)));
      },
    });
  }

  async function undo() {
    const n = notice;
    setNotice(null);
    try { await n?.undo?.(); } catch (err) { setError(`Could not undo: ${labErrorText(err)}`); }
  }

  // ── Drag and drop ─────────────────────────────────────────────────

  function canDrop(target: string | null): boolean {
    if (!drag) return false;
    if (drag.kind === "lab") {
      const lab = labs.find((l) => l.id === drag.id);
      return !!lab && labFolder(lab) !== target;
    }
    const folder = folders.find((f) => f.id === drag.id);
    if (!folder || folder.parent === target) return false;
    return !(target && folderAndDescendants(folders, folder.id).has(target));
  }

  function dragProps(item: NonNullable<Drag>): DragProps {
    return {
      draggable: true,
      onDragStart: (e: React.DragEvent) => {
        e.dataTransfer.setData("text/plain", item.id);
        e.dataTransfer.effectAllowed = "move";
        setDrag(item);
      },
      onDragEnd: () => { setDrag(null); setDropTarget(null); },
    };
  }

  function dropProps(target: string | null): DropProps {
    const key = target ?? "top";
    return {
      onDragOver: (e) => {
        if (!canDrop(target)) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = "move";
        if (dropTarget !== key) setDropTarget(key);
      },
      onDragLeave: (e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) {
          setDropTarget((t) => (t === key ? null : t));
        }
      },
      onDrop: (e) => {
        e.preventDefault();
        const item = drag;
        const ok = canDrop(target);
        setDrag(null);
        setDropTarget(null);
        if (!item || !ok) return;
        setError(null);
        const done = item.kind === "lab"
          ? moveLabTo(labs.find((l) => l.id === item.id)!, target)
          : moveFolderTo(folders.find((f) => f.id === item.id)!, target);
        done.catch((err) => setError(`Could not move: ${labErrorText(err)}`));
      },
    };
  }

  const isOver = (target: string | null) => dropTarget === (target ?? "top");

  // ── Folders ───────────────────────────────────────────────────────

  function closeDialog() {
    setDialog(null);
    setDialogError(null);
    setDialogBusy(false);
  }

  async function runDialog(action: () => Promise<void>) {
    setDialogBusy(true);
    setDialogError(null);
    try {
      await action();
      closeDialog();
    } catch (err) {
      setDialogError(labErrorText(err));
      setDialogBusy(false);
    }
  }

  async function removeFolder(folder: LabFolder) {
    const inside = contents.get(folder.id) ?? { labs: 0, folders: 0 };
    const destination = folderPathText(folders, folder.parent);
    const parent = folder.parent ? folders.find((f) => f.id === folder.parent) : null;
    const empty = inside.labs + inside.folders === 0;
    const ok = await confirm({
      tone: "warning",
      title: `Delete folder "${folder.name}"?`,
      message: empty
        ? "The folder is empty."
        : <>No labs are deleted: what it holds moves up to <strong className="text-fg">{destination}</strong>.</>,
      confirmLabel: "Delete folder",
      from: { label: "Folder", icon: Folder },
      to: { label: parent ? parent.name : "My labs", icon: FolderUp },
      details: [
        { label: "Labs", value: inside.labs },
        { label: "Folders", value: inside.folders },
      ],
      log: empty
        ? `%FOLDER-5-DELETE: ${folder.name} removed`
        : `%FOLDER-4-DELETE: Contents of ${folder.name} move to ${destination}`,
    });
    if (!ok) return;
    try {
      await deleteFolder(folder.id);
    } catch (err) {
      setError(`Could not delete "${folder.name}": ${labErrorText(err)}`);
      return;
    }
    setLabs((list) => list.map((l) => (l.folder === folder.id ? { ...l, folder: folder.parent } : l)));
    setFolders((list) => list
      .filter((f) => f.id !== folder.id)
      .map((f) => (f.parent === folder.id ? { ...f, parent: folder.parent } : f)));
    if (here === folder.id) openFolder(folder.parent);
  }

  const crumbs = folderPath(folders, here);
  const nothingAtAll = labs.length === 0 && folders.length === 0;
  const folderEmpty = !searching && shownFolders.length === 0 && shownLabs.length === 0;
  const newLabHref = here ? `/labs/workspace?new=1&folder=${here}` : "/labs/workspace?new=1";

  const folderItem = (f: LabFolder) => ({
    folder: f,
    inside: contents.get(f.id) ?? { labs: 0, folders: 0 },
    where: searching ? folderPathText(folders, f.parent) : null,
    over: isOver(f.id),
    dragging: drag?.kind === "folder" && drag.id === f.id,
    drag: dragProps({ kind: "folder", id: f.id }),
    drop: dropProps(f.id),
    onOpen: () => openFolder(f.id),
    onRename: () => setDialog({ kind: "rename", folder: f }),
    onMove: () => setDialog({ kind: "moveFolder", folder: f }),
    onDelete: () => void removeFolder(f),
  });

  const labItem = (lab: LabSummary) => ({
    lab,
    where: searching ? { id: labFolder(lab), text: folderPathText(folders, labFolder(lab)) } : null,
    onOpenFolder: openFolder,
    dragging: drag?.kind === "lab" && drag.id === lab.id,
    drag: dragProps({ kind: "lab", id: lab.id }),
    deleting: deletingId === lab.id,
    sharing: sharingId === lab.id,
    onDelete: () => void remove(lab),
    onToggleShare: () => void toggleShare(lab),
    onMove: () => setDialog({ kind: "moveLab", lab }),
  });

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
            placeholder="Search all folders" aria-label="Search your labs and folders"
            className="h-8 w-full rounded-md border border-line bg-panel pl-8 pr-2 text-xs text-fg placeholder:text-fg-subtle focus:border-accent focus:outline-none"
          />
        </div>
        <Button size="sm" variant="secondary" onClick={() => setDialog({ kind: "newFolder" })} disabled={loading}>
          <FolderPlus size={12} aria-hidden="true" /> New folder
        </Button>
        {here && (
          <Link href={newLabHref}>
            <Button size="sm" variant="secondary"><Plus size={12} aria-hidden="true" /> New lab here</Button>
          </Link>
        )}
        <div className="ml-auto flex rounded-md border border-line p-0.5" role="group" aria-label="View">
          <ViewButton active={view === "tiles"} onClick={() => changeView("tiles")} icon={LayoutGrid} label="Tiles" />
          <ViewButton active={view === "list"} onClick={() => changeView("list")} icon={List} label="List" />
        </div>
      </div>

      {/* Where we are */}
      {(here || searching) && !loading && (
        <nav aria-label="Folder" className="flex min-w-0 flex-wrap items-center gap-0.5 text-xs">
          {searching ? (
            <span className="text-fg-muted">
              Results in all folders for &ldquo;{query.trim()}&rdquo;
            </span>
          ) : (
            <>
              <Crumb label="My labs" icon={Home} onClick={() => openFolder(null)}
                drop={dropProps(null)} over={isOver(null)} />
              {crumbs.map((f, i) => (
                <span key={f.id} className="flex min-w-0 items-center gap-0.5">
                  <ChevronRight size={12} className="shrink-0 text-fg-subtle" aria-hidden="true" />
                  {i === crumbs.length - 1 ? (
                    <span aria-current="page" className="truncate px-1.5 py-1 font-semibold text-fg">{f.name}</span>
                  ) : (
                    <Crumb label={f.name} icon={Folder} onClick={() => openFolder(f.id)}
                      drop={dropProps(f.id)} over={isOver(f.id)} />
                  )}
                </span>
              ))}
            </>
          )}
        </nav>
      )}

      {notice && (
        <div role="status"
          className="auth-alert flex items-center gap-2 rounded-md border border-accent/25 bg-accent-subtle px-3 py-1.5 text-xs text-fg">
          <FolderInput size={13} className="text-accent" aria-hidden="true" />
          <span className="min-w-0 flex-1 truncate">{notice.text}</span>
          {notice.undo && (
            <button onClick={() => void undo()} className="flex items-center gap-1 font-medium text-accent hover:underline">
              <Undo2 size={12} aria-hidden="true" /> Undo
            </button>
          )}
        </div>
      )}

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
      ) : nothingAtAll && !error ? (
        <div className="rounded-md border border-dashed border-line px-6 py-10 text-center">
          <p className="text-sm text-fg">No labs yet</p>
          <p className="mt-1 text-xs text-fg-muted">
            Create a lab, add devices, cable them and click Save. It will appear here.
            Use folders to keep your labs in order.
          </p>
          <Link href="/labs/workspace?new=1" className="mt-4 inline-block">
            <Button size="sm"><Plus size={12} aria-hidden="true" /> New lab</Button>
          </Link>
        </div>
      ) : searching && shownFolders.length === 0 && shownLabs.length === 0 ? (
        <p className="py-6 text-center text-xs text-fg-muted">
          Nothing matches &ldquo;{query.trim()}&rdquo; in any folder.
        </p>
      ) : folderEmpty ? (
        <div className="rounded-md border border-dashed border-line px-6 py-10 text-center">
          <FolderOpen size={22} className="mx-auto text-fg-subtle" aria-hidden="true" />
          <p className="mt-2 text-sm text-fg">This folder is empty</p>
          <p className="mt-1 text-xs text-fg-muted">
            Drag labs or folders onto a folder or a breadcrumb, or use Move on a lab.
          </p>
          <Link href={newLabHref} className="mt-4 inline-block">
            <Button size="sm"><Plus size={12} aria-hidden="true" /> New lab here</Button>
          </Link>
        </div>
      ) : view === "tiles" ? (
        <div className="space-y-3">
          {shownFolders.length > 0 && (
            <ul className="grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-4" aria-label="Folders">
              {shownFolders.map((f) => (
                <li key={f.id}><FolderTile {...folderItem(f)} /></li>
              ))}
            </ul>
          )}
          {shownLabs.length > 0 && (
            <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3" aria-label="Labs">
              {shownLabs.map((lab) => (
                <li key={lab.id}><LabTile {...labItem(lab)} /></li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        <LabTable folders={shownFolders.map(folderItem)} labs={shownLabs.map(labItem)} />
      )}

      {/* Dialogs */}
      {dialog?.kind === "newFolder" && (
        <FolderNameDialog title="New folder" where={`In ${folderPathText(folders, here)}`}
          busy={dialogBusy} error={dialogError} onClose={closeDialog}
          onSubmit={(name) => void runDialog(async () => {
            const created = await createFolder(name, here);
            setFolders((list) => [...list, created]);
          })} />
      )}
      {dialog?.kind === "rename" && (
        <FolderNameDialog title="Rename folder" initialName={dialog.folder.name}
          where={`In ${folderPathText(folders, dialog.folder.parent)}`}
          busy={dialogBusy} error={dialogError} onClose={closeDialog}
          onSubmit={(name) => void runDialog(async () => {
            const saved = await updateFolder(dialog.folder.id, { name });
            setFolders((list) => list.map((f) => (f.id === saved.id ? saved : f)));
          })} />
      )}
      {dialog?.kind === "moveLab" && (
        <MoveDialog itemName={dialog.lab.name} folders={folders} current={labFolder(dialog.lab)}
          busy={dialogBusy} error={dialogError} onClose={closeDialog}
          onSubmit={(target) => void runDialog(() => moveLabTo(dialog.lab, target))} />
      )}
      {dialog?.kind === "moveFolder" && (
        <MoveDialog itemName={dialog.folder.name} folders={folders} current={dialog.folder.parent}
          disabled={folderAndDescendants(folders, dialog.folder.id)}
          busy={dialogBusy} error={dialogError} onClose={closeDialog}
          onSubmit={(target) => void runDialog(() => moveFolderTo(dialog.folder, target))} />
      )}
    </section>
  );
}

// ── Pieces ────────────────────────────────────────────────────────────────────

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

function Crumb({ label, icon: Icon, onClick, drop, over }: {
  label: string; icon: React.ElementType; onClick: () => void; drop: DropProps; over: boolean;
}) {
  return (
    <button onClick={onClick} {...drop}
      className={"flex min-w-0 items-center gap-1 rounded px-1.5 py-1 transition-colors " +
        (over ? "bg-accent-subtle text-accent ring-2 ring-accent/40"
              : "text-fg-muted hover:bg-overlay hover:text-fg")}>
      <Icon size={12} aria-hidden="true" className="shrink-0" />
      <span className="truncate">{label}</span>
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

/** "in Routing / OSPF" under a search result; opens that folder. */
function FoundIn({ where, onOpenFolder }: {
  where: { id: string | null; text: string }; onOpenFolder: (id: string | null) => void;
}) {
  return (
    <button onClick={() => onOpenFolder(where.id)}
      className="flex min-w-0 items-center gap-1 text-[11px] text-fg-subtle hover:text-accent">
      <Folder size={11} aria-hidden="true" className="shrink-0" />
      <span className="truncate">in {where.text}</span>
    </button>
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

interface FolderItemProps {
  folder: LabFolder;
  inside: { labs: number; folders: number };
  /** Where it is, when listed as a search result. */
  where: string | null;
  over: boolean;
  dragging: boolean;
  drag: DragProps;
  drop: DropProps;
  onOpen: () => void;
  onRename: () => void;
  onMove: () => void;
  onDelete: () => void;
}

function insideText(inside: { labs: number; folders: number }) {
  if (inside.labs + inside.folders === 0) return "Empty";
  return [inside.folders && plural(inside.folders, "folder"), inside.labs && plural(inside.labs, "lab")]
    .filter(Boolean).join(" · ");
}

function FolderActions({ item }: { item: FolderItemProps }) {
  const name = item.folder.name;
  return (
    <>
      <Button size="sm" variant="ghost" onClick={item.onRename} aria-label={`Rename ${name}`} title="Rename">
        <Pencil size={12} aria-hidden="true" />
      </Button>
      <Button size="sm" variant="ghost" onClick={item.onMove} aria-label={`Move ${name}`} title="Move to…">
        <FolderInput size={12} aria-hidden="true" />
      </Button>
      <Button size="sm" variant="ghost" onClick={item.onDelete} aria-label={`Delete folder ${name}`} title="Delete folder">
        <Trash2 size={12} aria-hidden="true" />
      </Button>
    </>
  );
}

/** "⋯" menu on a folder tile: Rename, Move to…, Delete folder. */
function FolderMenu({ item }: { item: FolderItemProps }) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  const choose = (action: () => void) => () => { setOpen(false); action(); };
  const entry = (label: string, Icon: React.ElementType, action: () => void, danger = false) => (
    <button role="menuitem" onClick={choose(action)}
      className={"flex w-full items-center gap-2 px-3 py-1.5 text-left text-xs hover:bg-overlay " +
        (danger ? "text-danger" : "text-fg")}>
      <Icon size={12} aria-hidden="true" /> {label}
    </button>
  );

  return (
    <div ref={ref} className="relative shrink-0 pr-1">
      <Button size="sm" variant="ghost" onClick={() => setOpen((o) => !o)}
        aria-label={`Actions for folder ${item.folder.name}`} aria-haspopup="menu" aria-expanded={open}>
        <MoreHorizontal size={14} aria-hidden="true" />
      </Button>
      {open && (
        <div role="menu" className="auth-alert absolute right-1 top-full z-20 mt-1 w-40 rounded-md border border-line bg-panel py-1 shadow-lg">
          {entry("Rename", Pencil, item.onRename)}
          {entry("Move to…", FolderInput, item.onMove)}
          {entry("Delete folder", Trash2, item.onDelete, true)}
        </div>
      )}
    </div>
  );
}

function FolderTile(item: FolderItemProps) {
  const Icon = item.over ? FolderOpen : Folder;
  return (
    <article {...item.drag} {...item.drop}
      className={"group relative flex h-full items-center rounded-md border bg-panel transition-[border-color,box-shadow,background-color,opacity] " +
        (item.over ? "border-accent bg-accent-subtle ring-2 ring-accent/30 "
                   : "border-line hover:border-accent ") +
        (item.dragging ? "opacity-50" : "")}>
      <button onClick={item.onOpen} className="flex min-w-0 flex-1 items-center gap-2.5 py-2.5 pl-3 pr-1 text-left"
        aria-label={`Open folder ${item.folder.name}`}>
        <Icon size={22} aria-hidden="true" className="shrink-0 fill-accent/15 text-accent" />
        <span className="min-w-0">
          <span className="block truncate text-[13px] font-medium text-fg" title={item.folder.name}>
            {item.folder.name}
          </span>
          <span className="block truncate text-[11px] text-fg-subtle">
            {item.where ? `in ${item.where}` : insideText(item.inside)}
          </span>
        </span>
      </button>
      <FolderMenu item={item} />
    </article>
  );
}

interface LabItemProps {
  lab: LabSummary;
  where: { id: string | null; text: string } | null;
  onOpenFolder: (id: string | null) => void;
  dragging: boolean;
  drag: DragProps;
  deleting: boolean;
  sharing: boolean;
  onDelete: () => void;
  onToggleShare: () => void;
  onMove: () => void;
}

function LabTile(item: LabItemProps) {
  const { lab } = item;
  return (
    <article {...item.drag}
      className={"group flex h-full flex-col rounded-md border border-line bg-panel transition-[border-color,opacity] hover:border-accent " +
        (item.dragging ? "opacity-50" : "")}>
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
      {(lab.parent || item.where) && (
        <div className="space-y-0.5 px-4 pb-2">
          {item.where && <FoundIn where={item.where} onOpenFolder={item.onOpenFolder} />}
          <CopiedFrom lab={lab} />
        </div>
      )}
      <div className="flex items-center gap-0.5 border-t border-line px-2 py-1.5">
        <span className="ml-2 mr-auto truncate text-[11px] text-fg-subtle"
          title={`Modified ${formatUpdated(lab.updated_at)}`}>
          {formatShortDate(lab.updated_at)}
        </span>
        <Link href={`/labs/workspace?lab=${lab.id}`}>
          <Button size="sm" variant="ghost" aria-label={`Open ${lab.name}`} title="Open">
            <FolderOpen size={12} aria-hidden="true" />
          </Button>
        </Link>
        <Button size="sm" variant="ghost" onClick={item.onMove} aria-label={`Move ${lab.name}`} title="Move to…">
          <FolderInput size={12} aria-hidden="true" />
        </Button>
        <ShareButton lab={lab} sharing={item.sharing} onToggle={item.onToggleShare} iconOnly />
        <Button size="sm" variant="ghost" onClick={item.onDelete} disabled={item.deleting} aria-label={`Delete ${lab.name}`}
          title="Delete">
          <Trash2 size={12} aria-hidden="true" />
          {item.deleting && <span>Deleting…</span>}
        </Button>
      </div>
    </article>
  );
}

function LabTable({ folders, labs }: { folders: FolderItemProps[]; labs: LabItemProps[] }) {
  return (
    <div className="overflow-x-auto rounded-md border border-line bg-panel">
      <table className="w-full min-w-[40rem] text-left text-xs">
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
          {folders.map((item) => (
            <tr key={item.folder.id} {...item.drag} {...item.drop}
              className={"border-t border-line " +
                (item.over ? "bg-accent-subtle outline outline-2 -outline-offset-2 outline-accent/50 "
                           : "hover:bg-overlay ") + (item.dragging ? "opacity-50" : "")}>
              <td className="max-w-[16rem] px-4 py-2">
                <button onClick={item.onOpen}
                  className="flex min-w-0 items-center gap-1.5 font-medium text-fg hover:text-accent hover:underline">
                  <Folder size={14} aria-hidden="true" className="shrink-0 fill-accent/15 text-accent" />
                  <span className="truncate">{item.folder.name}</span>
                </button>
              </td>
              <td className="px-4 py-2 text-fg-subtle">
                {item.where ? `in ${item.where}` : insideText(item.inside)}
              </td>
              <td className="px-3 py-2" />
              <td className="px-3 py-2" />
              <td className="px-3 py-2" />
              <td className="whitespace-nowrap px-4 py-2 text-fg-subtle">{formatUpdated(item.folder.updated_at)}</td>
              <td className="whitespace-nowrap px-2 py-1 text-right"><FolderActions item={item} /></td>
            </tr>
          ))}
          {labs.map((item) => {
            const { lab } = item;
            return (
              <tr key={lab.id} {...item.drag}
                className={"border-t border-line hover:bg-overlay " + (item.dragging ? "opacity-50" : "")}>
                <td className="max-w-[16rem] px-4 py-2">
                  <Link href={`/labs/workspace?lab=${lab.id}`}
                    className="block truncate font-medium text-fg hover:text-accent hover:underline">
                    {lab.name}
                  </Link>
                  {item.where && <FoundIn where={item.where} onOpenFolder={item.onOpenFolder} />}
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
                  <Button size="sm" variant="ghost" onClick={item.onMove} aria-label={`Move ${lab.name}`} title="Move to…">
                    <FolderInput size={12} aria-hidden="true" />
                  </Button>
                  <ShareButton lab={lab} sharing={item.sharing} onToggle={item.onToggleShare} iconOnly />
                  <Button size="sm" variant="ghost" onClick={item.onDelete} disabled={item.deleting}
                    aria-label={`Delete ${lab.name}`}>
                    <Trash2 size={12} aria-hidden="true" />
                  </Button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <p className="border-t border-line px-4 py-1.5 text-[11px] text-fg-subtle">
        {[folders.length && plural(folders.length, "folder"), plural(labs.length, "lab")].filter(Boolean).join(" · ")}
      </p>
    </div>
  );
}
