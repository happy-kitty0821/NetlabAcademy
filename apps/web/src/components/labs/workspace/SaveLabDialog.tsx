"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Save, X } from "lucide-react";
import type { LabFolder } from "@/lib/lab-api";
import { flattenFolders } from "@/lib/lab-folders";

const FIELD = "w-full rounded-md border border-line bg-panel px-2.5 py-1.5 text-[13px] text-fg outline-none focus:border-accent";
const LABEL = "text-[11px] font-semibold uppercase tracking-wide text-fg-muted";

/** Name / description dialog for saving the workspace as a lab (Enter saves, Escape cancels). */
export function SaveLabDialog({
  title, note, initialName = "", initialDescription = "", folders, initialFolder = null,
  saving = false, error, onSubmit, onClose,
}: {
  title: string;
  /** Short explanation shown under the title. */
  note?: string;
  initialName?: string;
  initialDescription?: string;
  /** The user's folders (null while loading). */
  folders?: LabFolder[] | null;
  /** Folder chosen at first; null: the top of My labs. */
  initialFolder?: string | null;
  saving?: boolean;
  error?: string | null;
  onSubmit: (name: string, description: string, folder: string | null) => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(initialName);
  const [description, setDescription] = useState(initialDescription);
  const [folder, setFolder] = useState<string | null>(initialFolder);
  const folderRows = useMemo(() => flattenFolders(folders ?? []), [folders]);
  // A remembered folder that no longer exists means the top.
  const known = folder === null || !folders || folderRows.some((r) => r.folder.id === folder);
  const nameRef = useRef<HTMLInputElement>(null);
  const trimmed = name.trim();

  useEffect(() => { nameRef.current?.select(); }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (trimmed && !saving) onSubmit(trimmed, description.trim(), known ? folder : null);
  };

  return (
    <div role="presentation" className="fixed inset-0 z-50 flex items-center justify-center bg-fg/35"
      onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <form role="dialog" aria-modal="true" aria-labelledby="save-lab-title" onSubmit={submit}
        className="flex w-90 flex-col gap-3 rounded-xl border border-line bg-panel p-4.5 shadow-xl">
        <div className="flex items-center justify-between">
          <h2 id="save-lab-title" className="text-sm font-bold text-fg">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="rounded p-1 text-fg-muted hover:bg-overlay">
            <X size={14} />
          </button>
        </div>

        {note && <p className="-mt-1 text-xs text-fg-muted">{note}</p>}

        <label className="flex flex-col gap-1">
          <span className={LABEL}>Name</span>
          <input ref={nameRef} value={name} maxLength={200} required className={FIELD}
            onChange={(e) => setName(e.target.value)} placeholder="e.g. VLAN trunking practice" />
        </label>

        <label className="flex flex-col gap-1">
          <span className={LABEL}>
            Description <span className="font-normal normal-case">(optional)</span>
          </span>
          <textarea value={description} rows={3} onChange={(e) => setDescription(e.target.value)}
            placeholder="What is this lab for?" className={FIELD + " resize-y"} />
        </label>

        <label className="flex flex-col gap-1">
          <span className={LABEL}>Folder</span>
          <select value={known ? folder ?? "" : ""} disabled={!folders}
            onChange={(e) => setFolder(e.target.value || null)} className={FIELD}>
            <option value="">{folders ? "My labs (top)" : "Loading folders…"}</option>
            {folderRows.map(({ folder: f, depth }) => (
              <option key={f.id} value={f.id}>{"\u2003".repeat(depth + 1)}{f.name}</option>
            ))}
          </select>
        </label>

        {error && <p role="alert" className="text-xs text-danger">{error}</p>}

        <div className="flex justify-end gap-2">
          <button type="button" onClick={onClose}
            className="rounded-md border border-line bg-surface px-3 py-1.5 text-xs text-fg hover:bg-overlay">
            Cancel
          </button>
          <button type="submit" disabled={!trimmed || saving}
            className="flex items-center gap-1.5 rounded-md border border-ok bg-ok px-3 py-1.5 text-xs font-semibold text-white disabled:cursor-not-allowed disabled:opacity-60">
            <Save size={12} aria-hidden="true" /> {saving ? "Saving…" : "Save"}
          </button>
        </div>
      </form>
    </div>
  );
}
