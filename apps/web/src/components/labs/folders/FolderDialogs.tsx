"use client";

/**
 * Dialogs for lab folders: naming one (new or rename) and choosing where to
 * move a lab or folder.  Enter submits, Escape or a click outside cancels.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { Folder, FolderInput, FolderPlus, Home, X } from "lucide-react";
import type { LabFolder } from "@/lib/lab-api";
import { flattenFolders } from "@/lib/lab-folders";

const FIELD = "w-full rounded-md border border-line bg-panel px-2.5 py-1.5 text-[13px] text-fg outline-none focus:border-accent";

function DialogFrame({ title, icon: Icon, onClose, onSubmit, children, footer }: {
  title: string; icon: React.ElementType; onClose: () => void;
  onSubmit: (e: React.FormEvent) => void; children: React.ReactNode; footer: React.ReactNode;
}) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div role="presentation"
      className="confirm-backdrop fixed inset-0 z-[60] flex items-center justify-center bg-fg/35 p-4"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <form role="dialog" aria-modal="true" aria-labelledby="folder-dialog-title" onSubmit={onSubmit}
        className="confirm-panel flex w-full max-w-sm flex-col gap-3 rounded-xl border border-line bg-panel p-4.5 shadow-xl">
        <div className="flex items-center gap-2">
          <Icon size={15} className="text-accent" aria-hidden="true" />
          <h2 id="folder-dialog-title" className="flex-1 text-sm font-bold text-fg">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Close"
            className="rounded p-1 text-fg-muted hover:bg-overlay">
            <X size={14} />
          </button>
        </div>
        {children}
        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose}
            className="rounded-md border border-line bg-surface px-3 py-1.5 text-xs text-fg hover:bg-overlay">
            Cancel
          </button>
          {footer}
        </div>
      </form>
    </div>
  );
}

/** Name a new folder, or rename one. */
export function FolderNameDialog({ title, initialName = "", where, busy, error, onSubmit, onClose }: {
  title: string;
  initialName?: string;
  /** Where the folder is, e.g. "In Routing". */
  where: string;
  busy: boolean;
  error: string | null;
  onSubmit: (name: string) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(initialName);
  const ref = useRef<HTMLInputElement>(null);
  const trimmed = name.trim();
  useEffect(() => { ref.current?.select(); }, []);

  return (
    <DialogFrame title={title} icon={FolderPlus} onClose={onClose}
      onSubmit={(e) => { e.preventDefault(); if (trimmed && !busy) onSubmit(trimmed); }}
      footer={
        <button type="submit" disabled={!trimmed || busy || trimmed === initialName}
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
          {busy ? "Saving…" : initialName ? "Rename" : "Create folder"}
        </button>
      }>
      <label className="flex flex-col gap-1">
        <span className="text-[11px] font-semibold uppercase tracking-wide text-fg-muted">Folder name</span>
        <input ref={ref} value={name} maxLength={100} required className={FIELD}
          onChange={(e) => setName(e.target.value)} placeholder="e.g. Routing" />
      </label>
      <p className="-mt-1 text-[11px] text-fg-subtle">{where}</p>
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </DialogFrame>
  );
}

/**
 * Choose a folder to move something into.  ``disabled`` folders (the item
 * itself and what is inside it, for a folder) can't be picked; ``current``
 * is where the item is now.
 */
export function MoveDialog({ itemName, folders, current, disabled, busy, error, onSubmit, onClose }: {
  itemName: string;
  folders: LabFolder[];
  current: string | null;
  disabled?: Set<string>;
  busy: boolean;
  error: string | null;
  onSubmit: (folder: string | null) => void;
  onClose: () => void;
}) {
  const [target, setTarget] = useState<string | null>(current);
  const rows = useMemo(() => flattenFolders(folders), [folders]);

  const option = (id: string | null, label: string, depth: number, icon: React.ElementType) => {
    const Icon = icon;
    const off = id !== null && !!disabled?.has(id);
    const selected = target === id;
    return (
      <li key={id ?? "top"}>
        <button type="button" disabled={off} onClick={() => setTarget(id)}
          onDoubleClick={() => { if (!off && id !== current) onSubmit(id); }}
          aria-pressed={selected}
          style={{ paddingLeft: `${0.5 + depth * 1.1}rem` }}
          className={"flex w-full items-center gap-1.5 rounded py-1 pr-2 text-left text-[13px] " +
            (selected ? "bg-accent-subtle font-medium text-accent "
              : off ? "cursor-not-allowed text-fg-subtle/60 " : "text-fg hover:bg-overlay ")}>
          <Icon size={13} aria-hidden="true" className="shrink-0" />
          <span className="truncate">{label}</span>
          {id === current && <span className="ml-auto shrink-0 text-[10px] text-fg-subtle">current</span>}
        </button>
      </li>
    );
  };

  return (
    <DialogFrame title={`Move "${itemName}"`} icon={FolderInput} onClose={onClose}
      onSubmit={(e) => { e.preventDefault(); if (!busy && target !== current) onSubmit(target); }}
      footer={
        <button type="submit" disabled={busy || target === current}
          className="rounded-md border border-accent bg-accent px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
          {busy ? "Moving…" : "Move here"}
        </button>
      }>
      <ul className="max-h-64 overflow-y-auto rounded-md border border-line bg-surface p-1" aria-label="Folders">
        {option(null, "My labs", 0, Home)}
        {rows.map(({ folder, depth }) => option(folder.id, folder.name, depth + 1, Folder))}
      </ul>
      {rows.length === 0 && (
        <p className="-mt-1 text-[11px] text-fg-subtle">No folders yet: create one with New folder.</p>
      )}
      {error && <p role="alert" className="text-xs text-danger">{error}</p>}
    </DialogFrame>
  );
}
