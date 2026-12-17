"use client";

/**
 * Drag-and-drop questions: items to match with targets, sort into groups or
 * put in order.
 *
 * Every move also works without dragging: select an item, then a place
 * (mouse, touch or keyboard).  On a touch screen an item is dragged by its
 * handle, so the page still scrolls when a finger lands on the rest of it.
 *
 * The answer is ["item>target", ...], as the server stores it.
 */

import { useEffect, useRef, useState } from "react";
import { Check, GripVertical, X } from "lucide-react";

interface Entry { id: string; text: string }

const DRAG_AFTER = 5;   // pixels a press may wander and still be a click

export const splitPair = (pair: string): [string, string] => {
  const at = pair.indexOf(">");
  return [pair.slice(0, at), pair.slice(at + 1)];
};

export function PlaceItems({ items, targets, many, ordered, answer, correct, onChange }: {
  items: Entry[];
  targets: Entry[];
  /** Several items can go to one target. */
  many: boolean;
  /** The targets are the places 1, 2, 3 … */
  ordered: boolean;
  answer: string[];
  correct?: string[] | null;
  onChange?: (answer: string[]) => void;
}) {
  const [held, setHeld] = useState<string | null>(null);
  const [drag, setDrag] = useState<{ id: string; x: number; y: number; over: string | null } | null>(null);
  const [said, setSaid] = useState("");
  const press = useRef<{ id: string; x: number; y: number; moved: boolean } | null>(null);
  const focusNext = useRef<string | null>(null);
  const root = useRef<HTMLDivElement>(null);

  const placed = new Map(answer.map(splitPair));
  const pool = items.filter((i) => !placed.has(i.id));
  const nameOf = (id: string) => items.find((i) => i.id === id)?.text ?? "";
  const placeName = (t: Entry) => (ordered ? `place ${t.text}` : t.text);

  // Moving an item redraws its button somewhere else; keep the keyboard there.
  useEffect(() => {
    if (!focusNext.current) return;
    root.current?.querySelector<HTMLElement>(`[data-item="${focusNext.current}"]`)?.focus({ preventScroll: true });
    focusNext.current = null;
  });

  useEffect(() => {
    if (!held) return;
    const cancel = (e: KeyboardEvent) => { if (e.key === "Escape") setHeld(null); };
    window.addEventListener("keydown", cancel);
    return () => window.removeEventListener("keydown", cancel);
  }, [held]);

  function put(id: string, target: string | null) {
    setHeld(null);
    if (!onChange || (placed.get(id) ?? null) === target) return;
    const next = new Map(placed);
    const from = next.get(id);
    next.delete(id);
    if (target !== null) {
      if (!many) {
        // The place was taken: the two change places, or the old one goes back.
        const there = [...next].find(([, t]) => t === target)?.[0];
        if (there) { next.delete(there); if (from) next.set(there, from); }
      }
      next.set(id, target);
    }
    const left = items.filter((i) => !next.has(i.id));
    focusNext.current = target !== null && left.length ? left[0].id : id;
    const place = targets.find((t) => t.id === target);
    setSaid(place ? `${nameOf(id)}: ${placeName(place)}` : `${nameOf(id)} taken back`);
    onChange(items.filter((i) => next.has(i.id)).map((i) => `${i.id}>${next.get(i.id)}`));
  }

  const placeAt = (x: number, y: number) =>
    document.elementFromPoint(x, y)?.closest<HTMLElement>("[data-place]")?.dataset.place ?? null;

  function itemButton(item: Entry, inPlace: boolean) {
    return (
      <span key={item.id} className={"flex min-w-0 items-stretch overflow-hidden rounded-md border text-sm transition-colors " +
        (held === item.id ? "border-accent bg-accent-subtle ring-1 ring-accent " : "border-line bg-panel hover:border-accent/60 ") +
        (drag?.id === item.id ? "opacity-40" : "")}>
        <button type="button" data-item={item.id} aria-pressed={held === item.id}
          onClick={() => {
            if (press.current?.moved) { press.current = null; return; }    // that was a drag
            setHeld((h) => (h === item.id ? null : item.id));
          }}
          onPointerDown={(e) => {
            if (e.button !== 0) return;
            press.current = { id: item.id, x: e.clientX, y: e.clientY, moved: false };
            e.currentTarget.setPointerCapture(e.pointerId);
          }}
          onPointerMove={(e) => {
            const p = press.current;
            if (!p || p.id !== item.id || !e.currentTarget.hasPointerCapture(e.pointerId)) return;
            if (!p.moved && Math.hypot(e.clientX - p.x, e.clientY - p.y) < DRAG_AFTER) return;
            p.moved = true;
            setDrag({ id: item.id, x: e.clientX, y: e.clientY, over: placeAt(e.clientX, e.clientY) });
          }}
          onPointerUp={(e) => {
            if (!press.current?.moved) return;
            setDrag(null);
            const over = placeAt(e.clientX, e.clientY);
            if (over !== null) put(item.id, over === "" ? null : over);
            // A drop outside the button gives no click to clear this.
            setTimeout(() => { press.current = null; }, 0);
          }}
          onPointerCancel={() => { press.current = null; setDrag(null); }}
          className="flex min-w-0 flex-1 cursor-grab select-none items-center gap-1 px-1.5 py-2 text-left text-fg outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent active:cursor-grabbing">
          <span className="touch-none self-stretch px-0.5 text-fg-subtle" aria-hidden="true"><GripVertical size={14} className="h-full" /></span>
          <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{item.text}</span>
        </button>
        {inPlace && (
          <button type="button" aria-label={`Take back: ${item.text}`} title="Take back" onClick={() => put(item.id, null)}
            className="shrink-0 px-2 text-fg-subtle hover:bg-overlay hover:text-fg">
            <X size={13} aria-hidden="true" />
          </button>
        )}
      </span>
    );
  }

  const label = (t: Entry) => ordered ? (
    <span className="mt-1.5 flex size-6 shrink-0 items-center justify-center rounded-full bg-overlay text-xs font-semibold tabular-nums text-fg-muted">
      {t.text}
    </span>
  ) : <span className="block whitespace-pre-wrap break-words text-sm font-medium text-fg">{t.text}</span>;
  const row = ordered ? "flex items-start gap-2.5 rounded-lg border px-2.5 py-2 " : "space-y-2 rounded-lg border px-3 py-2.5 ";

  // ── Reading it with the answers
  if (correct || !onChange) {
    const goes = new Map((correct ?? []).map(splitPair));
    const stray = items.filter((i) => correct && !goes.has(i.id));
    return (
      <div className="space-y-3">
        <ul className="space-y-2">
          {targets.map((t) => {
            const here = items.filter((i) => placed.get(i.id) === t.id);
            const missing = items.filter((i) => goes.get(i.id) === t.id && placed.get(i.id) !== t.id);
            return (
              <li key={t.id} className={row + "border-line bg-panel"}>
                {label(t)}
                <ul className="min-w-0 flex-1 space-y-1">
                  {here.map((i) => <Mark key={i.id} text={i.text} tone={!correct ? null : goes.get(i.id) === t.id ? "right" : "wrong"} />)}
                  {missing.map((i) => <Mark key={i.id} text={i.text} tone="missed" />)}
                </ul>
              </li>
            );
          })}
        </ul>
        {(correct ? stray : pool).length > 0 && (
          <div>
            <p className="mb-1 text-xs font-medium text-fg-muted">{correct ? "Not used" : "Items"}</p>
            <ul className="space-y-1">
              {(correct ? stray : pool).map((i) => (
                <Mark key={i.id} text={i.text} tone={correct && placed.has(i.id) ? "wrong" : null} />
              ))}
            </ul>
          </div>
        )}
      </div>
    );
  }

  // ── Answering it
  return (
    <div ref={root} className="grid grid-cols-1 items-start gap-4 sm:grid-cols-2">
      <div data-place="" onClick={(e) => { if (held && placed.has(held) && e.target === e.currentTarget) put(held, null); }}
        className={"space-y-2 rounded-lg border border-dashed p-2.5 sm:min-h-full " + (drag?.over === "" ? "border-accent bg-accent-subtle/40" : "border-line")}>
        <p className="text-[11px] font-semibold uppercase tracking-wide text-fg-muted">Items</p>
        {pool.map((i) => itemButton(i, false))}
        {!pool.length && <p className="py-2 text-center text-xs text-fg-subtle">All placed</p>}
      </div>
      <ul className="space-y-2">
        {targets.map((t) => {
          const here = items.filter((i) => placed.get(i.id) === t.id);
          const ready = held !== null && placed.get(held) !== t.id;
          return (
            <li key={t.id} data-place={t.id}
              className={row + (drag?.over === t.id ? "border-accent bg-accent-subtle" : ready ? "border-accent/50 bg-accent-subtle/30" : "border-line bg-surface")}>
              {label(t)}
              <div className="min-w-0 flex-1 space-y-1.5">
                {here.map((i) => itemButton(i, true))}
                {ready ? (
                  <button type="button" onClick={() => put(held, t.id)} aria-label={`Put “${nameOf(held)}” in ${placeName(t)}`}
                    className="w-full rounded-md border border-dashed border-accent px-2 py-2 text-xs font-medium text-accent hover:bg-accent-subtle">
                    {here.length && !many ? "Swap" : "Put here"}
                  </button>
                ) : !here.length && (
                  <span className="block rounded-md border border-dashed border-line px-2 py-2 text-center text-xs text-fg-subtle">Empty</span>
                )}
              </div>
            </li>
          );
        })}
      </ul>
      <p className="sr-only" role="status">{said}</p>
      {drag && (
        <span aria-hidden="true" style={{ left: drag.x, top: drag.y }}
          className="pointer-events-none fixed z-[200] max-w-60 -translate-x-1/2 -translate-y-1/2 truncate rounded-md border border-accent bg-panel px-3 py-2 text-sm text-fg shadow-lg">
          {nameOf(drag.id)}
        </span>
      )}
    </div>
  );
}

function Mark({ text, tone }: { text: string; tone: "right" | "wrong" | "missed" | null }) {
  const look = tone === "right" ? "border-ok/50 bg-ok/5" : tone === "wrong" ? "border-danger/50 bg-danger/5"
    : tone === "missed" ? "border-dashed border-ok/60" : "border-line";
  return (
    <li className={"flex items-start gap-2 rounded-md border px-2.5 py-1.5 text-sm text-fg " + look}>
      <span className="min-w-0 flex-1 whitespace-pre-wrap break-words">{text}</span>
      {tone === "wrong" ? (
        <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-semibold leading-5 text-danger"><X size={13} aria-hidden="true" /> Wrong</span>
      ) : tone && (
        <span className="inline-flex shrink-0 items-center gap-1 text-[11px] font-semibold leading-5 text-ok">
          <Check size={13} aria-hidden="true" /> {tone === "right" ? "Correct" : "Belongs here"}
        </span>
      )}
    </li>
  );
}
