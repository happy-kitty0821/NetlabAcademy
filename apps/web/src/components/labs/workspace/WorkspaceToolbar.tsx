"use client";

import {
  Play, Square, RotateCcw, Trash2, AlertTriangle, Network,
  Save, CopyPlus, FolderOpen, FilePlus2, CheckCircle2, Eye, ClipboardList, Lock, Send,
} from "lucide-react";
import Link from "next/link";
import type { SimState } from "@/app/(dashboard)/labs/workspace/page";

const BADGE: Record<SimState, { label: string; tone: string; dot: string }> = {
  stopped:  { label: "STOPPED",  tone: "border-line bg-surface text-fg-muted",   dot: "bg-fg-muted" },
  starting: { label: "STARTING", tone: "border-warn/30 bg-warn/10 text-warn",    dot: "bg-warn" },
  running:  { label: "ACTIVE",   tone: "border-ok/30 bg-ok/10 text-ok",          dot: "bg-ok" },
  stopping: { label: "STOPPING", tone: "border-danger/30 bg-danger/10 text-danger", dot: "bg-danger" },
};

type Tone = "accent" | "neutral" | "ok" | "danger";
const TONES: Record<Tone, string> = {
  accent:  "border-accent/30 bg-accent-subtle text-accent",
  neutral: "border-line bg-surface text-fg-muted hover:text-fg",
  ok:      "border-ok/30 bg-ok/10 text-ok",
  danger:  "border-danger/30 bg-danger/10 text-danger",
};

interface WorkspaceToolbarProps {
  simState:  SimState;
  sessionId: string | null;
  nodeCount: number;
  onStart:   () => void;
  onStop:    () => void;
  onWipe:    () => void;
  /** Devices have saved configurations to reset (Wipe works when stopped too). */
  canWipe?:  boolean;
  onClear:   () => void;
  error:     string | null;
  /** Saved-lab name; null for an unsaved canvas. */
  labName:   string | null;
  /** Owner of the open lab when it is someone else's shared lab (Save makes a copy). */
  labOwner?: string | null;
  /** Save makes a copy (someone else's lab, or a turned-in assignment lab). */
  saveAsCopy?: boolean;
  /** An exam question's lab: it's saved by itself, and can't be copied or swapped for another. */
  exam?: boolean;
  /** The assignment this lab is a student's work for. */
  assignment?: { title: string; href: string; locked: boolean; returned: boolean; canTurnIn: boolean } | null;
  onTurnIn?: () => void;
  /** Canvas differs from what was last saved/opened. */
  dirty:     boolean;
  saving:    boolean;
  /** Short success message (e.g. "Saved"). */
  notice:    string | null;
  onSave:    () => void;
  onSaveAs:  () => void;
  onOpen:    () => void;
  onNew:     () => void;
}

export function WorkspaceToolbar({
  simState, sessionId, nodeCount,
  onStart, onStop, onWipe, canWipe, onClear, error,
  labName, labOwner, saveAsCopy, exam, assignment, onTurnIn, dirty, saving, notice, onSave, onSaveAs, onOpen, onNew,
}: WorkspaceToolbarProps) {
  const copyMode = Boolean(labOwner || saveAsCopy);
  const badge     = BADGE[simState];
  const isRunning = simState === "running";
  const isBusy    = simState === "starting" || simState === "stopping";
  const canStart  = !isRunning && !isBusy && nodeCount > 0;

  return (
    <div className="flex h-11 min-w-0 shrink-0 select-none items-center gap-2.5 overflow-x-auto border-b border-line bg-panel px-3">
      {/* Lab name */}
      <div className="flex items-center gap-1.5">
        <Network size={14} className="text-accent" aria-hidden="true" />
        <span title={exam ? "An exam question's lab" : labName ? `Saved lab: ${labName}` : "Not saved yet"}
          className="max-w-40 truncate font-mono text-[13px] font-bold text-fg">
          {labName ?? (exam ? "Exam lab" : "Untitled Lab")}
        </span>
        {dirty && <span title="Unsaved changes" aria-label="Unsaved changes" className="size-1.5 rounded-full bg-warn" />}
        {labOwner && (
          <span title={assignment
            ? `${labOwner}'s work for "${assignment.title}". You can run it here; Save makes your own copy.`
            : `Shared by ${labOwner}. You can change and run it here; Save makes your own copy.`}
            className="flex shrink-0 items-center gap-1 rounded border border-line bg-surface px-1.5 py-0.5 text-[11px] text-fg-muted">
            <Eye size={11} aria-hidden="true" />
            <span className="max-w-32 truncate">by {labOwner}</span>
          </span>
        )}
        {assignment && (
          <Link href={assignment.href}
            title={assignment.locked
              ? `Turned in for "${assignment.title}". It's locked until it's unsubmitted or returned; Save makes a copy.`
              : `Your work for the assignment "${assignment.title}". Open the assignment.`}
            className={"flex shrink-0 items-center gap-1 rounded border px-1.5 py-0.5 text-[11px] hover:underline " +
              (assignment.locked ? "border-ok/30 bg-ok/10 text-ok" : "border-accent/30 bg-accent-subtle text-accent")}>
            {assignment.locked ? <Lock size={11} aria-hidden="true" /> : <ClipboardList size={11} aria-hidden="true" />}
            <span className="max-w-36 truncate">{assignment.title}</span>
            {assignment.locked && <span className="font-semibold">· Turned in</span>}
            {!assignment.locked && assignment.returned && <span className="font-semibold">· Returned</span>}
          </Link>
        )}
      </div>

      {/* Lab file actions */}
      {!exam && <div className="flex gap-1">
        <Btn onClick={onSave} disabled={saving || nodeCount === 0} tone="accent"
          title={copyMode ? "Save your own copy of this lab (Ctrl+S)"
            : labName ? "Save changes (Ctrl+S)" : "Save as a new lab (Ctrl+S)"}
          icon={copyMode ? <CopyPlus size={12} /> : <Save size={12} />}
          label={saving ? "Saving…" : copyMode ? "Save a copy" : "Save"} />
        {assignment?.canTurnIn && onTurnIn && (
          <Btn onClick={onTurnIn} disabled={saving || nodeCount === 0} tone="ok"
            title={`Turn in your work for "${assignment.title}"`} icon={<Send size={12} />}
            label={assignment.returned ? "Turn in again" : "Turn in"} />
        )}
        <Btn onClick={onSaveAs} disabled={saving || nodeCount === 0} tone="neutral"
          title="Save a copy as a new lab" icon={<CopyPlus size={12} />} label="Save as" />
        <Btn onClick={onOpen} tone="neutral" title="Open a saved lab" icon={<FolderOpen size={12} />} label="Open" />
        <Btn onClick={onNew} tone="neutral" title="Start a new, empty lab" icon={<FilePlus2 size={12} />} label="New" />
      </div>}

      <span className="h-5 w-px shrink-0 bg-line" />

      {/* Simulation controls */}
      <div className="flex gap-1">
        <Btn onClick={onStart} disabled={!canStart} tone="ok"
          title={nodeCount === 0 ? "Add devices first" : "Start simulation"}
          icon={<Play size={12} />} label="Start" />
        <Btn onClick={onStop} disabled={!isRunning} tone="danger"
          title="Stop simulation" icon={<Square size={12} />} label="Stop" />
        {!exam && <Btn onClick={onWipe} disabled={!isRunning && !sessionId && !canWipe} tone="neutral"
          title="Reset every device to factory settings (erases saved configurations)"
          icon={<RotateCcw size={12} />} label="Wipe" />}
      </div>

      {!exam && <span className="h-5 w-px shrink-0 bg-line" />}

      {!exam && <button onClick={onClear} title="Clear canvas"
        className="flex shrink-0 items-center gap-1.5 rounded-md border border-transparent px-2 py-1 font-mono text-[11px] text-fg-muted transition-colors hover:border-danger/30 hover:bg-danger/10 hover:text-danger">
        <Trash2 size={11} aria-hidden="true" /> Clear
      </button>}

      <div className="flex-1" />

      {notice && !error && (
        <div role="status" className="flex items-center gap-1.5 font-mono text-[11px] text-ok">
          <CheckCircle2 size={11} aria-hidden="true" /> {notice}
        </div>
      )}

      {error && (
        <div role="alert" className="flex max-w-80 items-center gap-1.5 truncate font-mono text-[11px] text-danger">
          <AlertTriangle size={11} className="shrink-0" aria-hidden="true" />
          <span className="truncate">{error}</span>
        </div>
      )}

      {sessionId && <span className="font-mono text-[10px] text-fg-subtle">{sessionId.slice(0, 8)}</span>}

      <div className={"flex shrink-0 items-center gap-1.5 rounded-full border px-2.5 py-0.5 font-mono text-[11px] font-bold " + badge.tone}>
        <span className={"size-1.5 rounded-full " + badge.dot + (isRunning || isBusy ? " animate-pulse" : "")} />
        {badge.label}
      </div>
    </div>
  );
}

function Btn({ onClick, disabled = false, tone, title, icon, label }: {
  onClick: () => void; disabled?: boolean; tone: Tone;
  title: string; icon: React.ReactNode; label: string;
}) {
  return (
    <button onClick={onClick} disabled={disabled} title={title}
      className={"flex shrink-0 items-center gap-1.5 whitespace-nowrap rounded-md border px-2 py-1 font-mono text-[11px] font-semibold transition-opacity " +
        (disabled ? "cursor-not-allowed border-line bg-surface text-fg-muted opacity-50" : TONES[tone])}>
      {icon}{label}
    </button>
  );
}
