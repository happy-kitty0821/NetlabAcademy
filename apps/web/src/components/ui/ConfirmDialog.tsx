"use client";

/**
 * Network-themed confirmation dialog, replacing the browser's confirm().
 *
 *   const confirm = useConfirm();
 *   if (!(await confirm({ title: "Delete lab?", ... }))) return;
 *
 * The picture is a link going down: the thing you have (a canvas, a lab) on
 * the left, what the action leads to on the right, and the cable between
 * them cut, with packets dropping at the break.  An optional IOS-style
 * syslog line types itself out underneath.
 *
 * Escape, the Cancel button and a click outside all answer "no".  Cancel
 * has the focus to begin with, so Enter never confirms a destructive action
 * by accident.  Animations are off under prefers-reduced-motion.
 */

import {
  createContext, useCallback, useContext, useEffect, useRef, useState,
  type ReactNode,
} from "react";
import { X, type LucideIcon } from "lucide-react";

export type ConfirmTone = "danger" | "warning" | "accent";

export interface ConfirmOptions {
  title: string;
  message: ReactNode;
  confirmLabel: string;
  cancelLabel?: string;
  tone?: ConfirmTone;
  /** The node on the left: what the user has now. */
  from: { label: string; icon: LucideIcon };
  /** The node on the right: where the action leads. */
  to: { label: string; icon: LucideIcon };
  /** Short facts shown as a list, e.g. [{ label: "Devices", value: 4 }]. */
  details?: { label: string; value: ReactNode }[];
  /** IOS-style syslog line, e.g. "%LAB-4-UNSAVED: 4 devices not saved". */
  log?: string;
}

type Confirm = (options: ConfirmOptions) => Promise<boolean>;

const ConfirmContext = createContext<Confirm | null>(null);

/** Ask the user to confirm; resolves true for the confirm button. */
export function useConfirm(): Confirm {
  const confirm = useContext(ConfirmContext);
  if (!confirm) throw new Error("useConfirm must be used inside <ConfirmProvider>.");
  return confirm;
}

interface Pending { options: ConfirmOptions; resolve: (ok: boolean) => void }

/** How long the closing animation runs before the dialog unmounts. */
const CLOSE_MS = 150;

export function ConfirmProvider({ children }: { children: ReactNode }) {
  const [pending, setPending] = useState<Pending | null>(null);
  const [closing, setClosing] = useState(false);
  const pendingRef = useRef<Pending | null>(null);
  const closeTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const confirm = useCallback<Confirm>((options) => new Promise<boolean>((resolve) => {
    // A second question replaces the first, which counts as cancelled.
    pendingRef.current?.resolve(false);
    if (closeTimer.current) clearTimeout(closeTimer.current);
    const next = { options, resolve };
    pendingRef.current = next;
    setClosing(false);
    setPending(next);
  }), []);

  const answer = useCallback((ok: boolean) => {
    const current = pendingRef.current;
    if (!current) return;
    pendingRef.current = null;
    current.resolve(ok);
    setClosing(true);
    closeTimer.current = setTimeout(() => { setPending(null); setClosing(false); }, CLOSE_MS);
  }, []);

  useEffect(() => () => {
    if (closeTimer.current) clearTimeout(closeTimer.current);
    pendingRef.current?.resolve(false);
  }, []);

  return (
    <ConfirmContext.Provider value={confirm}>
      {children}
      {pending && (
        <ConfirmDialog options={pending.options} closing={closing}
          onConfirm={() => answer(true)} onCancel={() => answer(false)} />
      )}
    </ConfirmContext.Provider>
  );
}

const TONE: Record<ConfirmTone, { text: string; soft: string; border: string; button: string; dot: string }> = {
  danger: {
    text: "text-danger", soft: "bg-danger/10", border: "border-danger/40",
    button: "border-danger bg-danger text-white hover:brightness-110", dot: "bg-danger",
  },
  warning: {
    text: "text-warn", soft: "bg-warn/10", border: "border-warn/40",
    button: "border-warn bg-warn text-white hover:brightness-110", dot: "bg-warn",
  },
  accent: {
    text: "text-accent", soft: "bg-accent-subtle", border: "border-accent/40",
    button: "border-accent bg-accent text-white hover:bg-accent-strong", dot: "bg-accent",
  },
};

function ConfirmDialog({ options, closing, onConfirm, onCancel }: {
  options: ConfirmOptions; closing: boolean; onConfirm: () => void; onCancel: () => void;
}) {
  const tone = TONE[options.tone ?? "warning"];
  const cancelRef = useRef<HTMLButtonElement>(null);
  const confirmRef = useRef<HTMLButtonElement>(null);
  const FromIcon = options.from.icon;
  const ToIcon = options.to.icon;

  // Focus Cancel; restore focus to where it was on close.
  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    cancelRef.current?.focus();
    return () => previous?.focus?.();
  }, []);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); onCancel(); }
      if (e.key === "Tab") {        // keep focus on the two buttons
        e.preventDefault();
        const toConfirm = document.activeElement === cancelRef.current;
        (toConfirm ? confirmRef : cancelRef).current?.focus();
      }
    };
    window.addEventListener("keydown", onKey, true);
    return () => window.removeEventListener("keydown", onKey, true);
  }, [onCancel]);

  return (
    <div role="presentation"
      className={"confirm-backdrop fixed inset-0 z-[60] flex items-center justify-center bg-fg/40 p-4 backdrop-blur-[2px] " +
        (closing ? "confirm-out" : "")}
      onMouseDown={(e) => { if (e.target === e.currentTarget) onCancel(); }}>
      <div role="alertdialog" aria-modal="true" aria-labelledby="confirm-title" aria-describedby="confirm-message"
        className={"confirm-panel w-full max-w-md overflow-hidden rounded-xl border border-line bg-panel shadow-2xl " +
          (closing ? "confirm-out" : "")}>

        {/* Link-down illustration */}
        <div className={"relative border-b border-line px-6 pb-3 pt-5 " + tone.soft} aria-hidden="true">
          <div className="flex items-center gap-2">
            <Node icon={FromIcon} label={options.from.label} className={"border-line bg-panel " + tone.text}>
              <span className={"confirm-led absolute right-1 top-1 size-1.5 rounded-full " + tone.dot} />
            </Node>

            <div className="relative h-10 flex-1">
              {/* Cable: live up to the break, dead after it */}
              <span className={"absolute left-0 top-1/2 h-0.5 w-1/2 -translate-y-1/2 rounded-full " + tone.dot} />
              <span className="absolute right-0 top-1/2 w-1/2 -translate-y-1/2 border-t-2 border-dashed border-fg-subtle/40" />
              {/* Packets dropping at the break */}
              {[0, 1, 2].map((i) => (
                <span key={i} style={{ animationDelay: `${i * 0.55}s` }}
                  className={"confirm-packet absolute top-1/2 size-2 rounded-full " + tone.dot} />
              ))}
              {/* The break */}
              <span className={"confirm-break absolute left-1/2 top-1/2 flex size-5 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border-2 bg-panel " +
                tone.border + " " + tone.text}>
                <X size={11} strokeWidth={3} />
              </span>
            </div>

            <Node icon={ToIcon} label={options.to.label}
              className="border-dashed border-fg-subtle/50 bg-panel/60 text-fg-subtle" />
          </div>

          {options.log && (
            <p className="mt-3 overflow-hidden whitespace-nowrap font-mono text-[10.5px] text-fg-muted">
              <span className="confirm-type inline-block max-w-full overflow-hidden align-bottom"
                style={{ ["--chars" as string]: options.log.length }}>
                {options.log}
              </span>
              <span className="confirm-caret ml-px inline-block h-3 w-1.5 translate-y-0.5 bg-fg-muted/70" />
            </p>
          )}
        </div>

        {/* Text and actions */}
        <div className="space-y-3 px-6 pb-5 pt-4">
          <h2 id="confirm-title" className="text-[15px] font-semibold text-fg">{options.title}</h2>
          <div id="confirm-message" className="text-[13px] leading-relaxed text-fg-muted">{options.message}</div>

          {options.details && options.details.length > 0 && (
            <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 rounded-md border border-line bg-surface px-3 py-2 font-mono text-[11.5px]">
              {options.details.map((d) => (
                <div key={d.label} className="contents">
                  <dt className="text-fg-subtle">{d.label}</dt>
                  <dd className="truncate text-fg">{d.value}</dd>
                </div>
              ))}
            </dl>
          )}

          <div className="flex justify-end gap-2 pt-1">
            <button ref={cancelRef} type="button" onClick={onCancel}
              className="rounded-md border border-line bg-surface px-3.5 py-1.5 text-xs font-medium text-fg transition-colors hover:bg-overlay">
              {options.cancelLabel ?? "Cancel"}
            </button>
            <button ref={confirmRef} type="button" onClick={onConfirm}
              className={"rounded-md border px-3.5 py-1.5 text-xs font-semibold transition-[filter,background-color] " + tone.button}>
              {options.confirmLabel}
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}

function Node({ icon: Icon, label, className, children }: {
  icon: LucideIcon; label: string; className: string; children?: ReactNode;
}) {
  return (
    <div className="flex w-20 shrink-0 flex-col items-center gap-1">
      <div className={"relative flex size-11 items-center justify-center rounded-lg border-2 shadow-sm " + className}>
        <Icon size={20} />
        {children}
      </div>
      <span className="max-w-full truncate text-[10px] font-medium uppercase tracking-wide text-fg-muted">{label}</span>
    </div>
  );
}
