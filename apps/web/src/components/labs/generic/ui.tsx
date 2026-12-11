"use client";

/**
 * Small building blocks shared by the generic switch, router and hub
 * panels: compact inputs, a section heading, a table and add / remove
 * buttons, in the bottom panel's dense style.
 */

import { Plus, Trash2 } from "lucide-react";

export const INPUT = "w-full min-w-0 rounded border border-line bg-panel px-1.5 py-1 font-mono text-[12px] text-fg " +
  "outline-none focus:border-accent disabled:opacity-50";
export const SELECT = "min-w-0 rounded border border-line bg-panel px-1 py-1 text-[12px] text-fg outline-none " +
  "focus:border-accent disabled:opacity-50";
export const TH = "whitespace-nowrap px-1.5 pb-1 text-left text-[11px] font-semibold text-fg-muted";
export const TD = "px-1.5 py-0.5 align-middle";

export function Section({ title, hint, children, actions }: {
  title: string; hint?: React.ReactNode; children: React.ReactNode; actions?: React.ReactNode;
}) {
  return (
    <section className="min-w-0">
      <div className="mb-1.5 flex items-center gap-2">
        <h3 className="flex-1 text-[11px] font-bold uppercase tracking-wider text-fg-muted">{title}</h3>
        {actions}
      </div>
      {hint && <p className="mb-2 max-w-3xl leading-relaxed text-fg-muted">{hint}</p>}
      {children}
    </section>
  );
}

/** A table that scrolls sideways on narrow screens instead of squashing. */
export function Table({ head, children, empty }: {
  head: React.ReactNode[]; children: React.ReactNode; empty?: string;
}) {
  const rows = Array.isArray(children) ? children.filter(Boolean).length : children ? 1 : 0;
  if (!rows && empty) return <p className="text-fg-subtle">{empty}</p>;
  return (
    <div className="max-w-full overflow-x-auto">
      <table className="border-separate border-spacing-y-0.5">
        <thead><tr>{head.map((h, i) => <th key={i} className={TH}>{h}</th>)}</tr></thead>
        <tbody>{children}</tbody>
      </table>
    </div>
  );
}

export function Check({ label, checked, onChange, disabled, children }: {
  label: string; checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; children?: React.ReactNode;
}) {
  return (
    <label className={"inline-flex items-center gap-1.5 " + (disabled ? "opacity-50" : "cursor-pointer")}>
      <input type="checkbox" checked={checked} disabled={disabled} aria-label={children ? undefined : label}
        className="accent-accent" onChange={(e) => onChange(e.target.checked)} />
      {children}
    </label>
  );
}

export function AddButton({ onClick, children, disabled }: {
  onClick: () => void; children: React.ReactNode; disabled?: boolean;
}) {
  return (
    <button type="button" data-ripple disabled={disabled} onClick={onClick}
      className="mt-1 flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay disabled:opacity-40">
      <Plus size={12} aria-hidden="true" /> {children}
    </button>
  );
}

export function RemoveButton({ label, onClick, disabled, title }: {
  label: string; onClick: () => void; disabled?: boolean; title?: string;
}) {
  return (
    <button type="button" data-ripple aria-label={label} title={title ?? label} disabled={disabled} onClick={onClick}
      className="rounded p-1 text-fg-muted hover:text-danger disabled:opacity-30 disabled:hover:text-fg-muted">
      <Trash2 size={13} aria-hidden="true" />
    </button>
  );
}

/** Ports to pick several of (LAG members, mirror sources): toggle chips. */
export function PortChips({ ports, selected, onChange, disabled, label }: {
  ports: string[]; selected: string[]; onChange: (next: string[]) => void;
  disabled?: (port: string) => string | false; label: string;
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap gap-1">
      {ports.map((p) => {
        const on = selected.includes(p);
        const why = !on && disabled ? disabled(p) : false;
        return (
          <button key={p} type="button" data-ripple aria-pressed={on} disabled={Boolean(why)}
            title={why || undefined}
            onClick={() => onChange(on ? selected.filter((x) => x !== p) : [...selected, p])}
            className={"rounded border px-1.5 py-0.5 font-mono text-[11px] disabled:opacity-35 " +
              (on ? "border-accent bg-accent-subtle text-accent" : "border-line text-fg-muted hover:text-fg")}>
            {p.replace("ethernet", "e")}
          </button>
        );
      })}
    </div>
  );
}

/** A coloured port state word. */
export function StateText({ state }: { state: string }) {
  const tone = state === "up" ? "text-ok" : state === "err-disabled" ? "text-danger"
    : state === "disabled" ? "text-fg-subtle" : "text-warn";
  return <span className={"font-medium " + tone}>{state}</span>;
}

/** Whole numbers typed into a field: NaN while empty. */
export function num(value: string): number {
  return value.trim() === "" ? NaN : Number(value);
}
