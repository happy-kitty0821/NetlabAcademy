"use client";

/**
 * Packets shown with a question, and the part of the question form that
 * picks them from the instructor's saved captures.
 *
 * It reads like the lab's packet capture view (a packet list, a display
 * filter in Wireshark's syntax, the selected packet's layers), but the
 * packets were kept with the question, so no lab has to run.
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { Activity, ChevronRight, Filter as FilterIcon, LoaderCircle, RefreshCw, Trash2, X } from "lucide-react";
import { FIELD, LABEL } from "@/components/courses/CourseDialogs";
import { PacketRow, TreeItem } from "@/components/labs/workspace/CapturePane";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { compileFilter, FilterError, filterFor } from "@/lib/capture-filter";
import {
  captureHref, deleteCapture, getCapture, listCaptures, plural, type CaptureInfo, type KeptPacket,
} from "@/lib/exams-api";
import { errorText } from "@/lib/users-api";

const COLUMNS = ["No.", "Time", "Interface", "Source", "Destination", "Protocol", "Length", "Info"];

/** The packets at an address of the API (``captureHref`` or ``attemptCaptureHref``). */
export function PacketCapture({ from }: { from: string | null | undefined }) {
  // A different capture starts afresh: no filter, nothing selected.
  return from ? <Loaded key={from} from={from} /> : null;
}

function Loaded({ from }: { from: string }) {
  const [packets, setPackets] = useState<KeptPacket[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tries, setTries] = useState(0);

  useEffect(() => {
    let live = true;
    getCapture(from)
      .then((c) => { if (live) setPackets(c.packets); })
      .catch((err) => { if (live) setError(errorText(err)); });
    return () => { live = false; };
  }, [from, tries]);

  return (
    <figure className="overflow-hidden rounded-lg border border-line">
      <figcaption className="flex items-center border-b border-line bg-overlay px-3 py-1 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
        <span className="flex-1">Packet capture</span>
        {packets && <span className="font-normal normal-case tracking-normal">{plural(packets.length, "packet")}</span>}
      </figcaption>
      {packets ? <Packets packets={packets} /> : error ? (
        <div role="alert" className="flex flex-wrap items-center gap-3 px-3 py-3 text-xs text-danger">
          <span>The packets could not be loaded. {error}</span>
          <button type="button" data-ripple onClick={() => { setError(null); setTries((n) => n + 1); }}
            className="inline-flex items-center gap-1 rounded-md border border-line bg-panel px-2 py-1 font-medium text-fg hover:bg-overlay">
            <RefreshCw size={12} aria-hidden="true" /> Try again
          </button>
        </div>
      ) : (
        <p role="status" className="flex items-center gap-2 px-3 py-6 text-xs text-fg-muted">
          <LoaderCircle size={13} className="animate-spin" aria-hidden="true" /> Loading the packets
        </p>
      )}
    </figure>
  );
}

function Packets({ packets }: { packets: KeptPacket[] }) {
  const [draft, setDraft] = useState("");
  const [selected, setSelected] = useState<number | null>(null);
  const listRef = useRef<HTMLDivElement>(null);

  // The list follows the filter as it is typed; while it isn't valid, the last valid one stays.
  const [applied, setApplied] = useState("");
  const problem = useMemo(() => {
    try { compileFilter(draft); return null; }
    catch (e) { return e instanceof FilterError ? e.message : "This filter is not valid."; }
  }, [draft]);
  const shown = useMemo(() => {
    const test = compileFilter(applied);
    return packets.filter((p) => test(p.fields));
  }, [packets, applied]);

  function filter(text: string) {
    setDraft(text);
    try { compileFilter(text); setApplied(text); } catch { /* the line under the box says why */ }
  }

  const packet = packets.find((p) => p.no === selected);

  useEffect(() => {
    // Only the list scrolls: scrollIntoView would move the page too.
    const list = listRef.current;
    const row = list?.querySelector<HTMLElement>('tr[aria-selected="true"]');
    if (!list || !row) return;
    const head = list.querySelector("thead")?.clientHeight ?? 0;
    if (row.offsetTop < list.scrollTop + head) list.scrollTop = row.offsetTop - head;
    else if (row.offsetTop + row.offsetHeight > list.scrollTop + list.clientHeight) {
      list.scrollTop = row.offsetTop + row.offsetHeight - list.clientHeight;
    }
  }, [selected]);

  function move(step: number) {
    const i = shown.findIndex((p) => p.no === selected);
    const next = shown[Math.min(shown.length - 1, Math.max(0, i < 0 ? 0 : i + step))];
    if (next) setSelected(next.no);
  }

  return (
    <div className="bg-panel">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line px-3 py-1.5 text-xs text-fg-muted">
        <div className={"flex min-w-[12rem] flex-1 items-center rounded border bg-panel focus-within:border-accent " +
          (problem ? "border-danger" : applied.trim() ? "border-ok" : "border-line")}>
          <FilterIcon size={12} className="ml-1.5 shrink-0 text-fg-subtle" aria-hidden="true" />
          <input value={draft} onChange={(e) => filter(e.target.value)} spellCheck={false} autoComplete="off"
            // In the question form, Enter would save the question.
            onKeyDown={(e) => { if (e.key === "Enter") e.preventDefault(); }}
            aria-label="Display filter" aria-invalid={problem !== null}
            placeholder="Display filter, e.g. arp, ip.addr == 10.0.0.1"
            className="min-w-0 flex-1 bg-transparent px-1.5 py-1 font-mono text-xs text-fg outline-none placeholder:text-fg-subtle" />
          {draft && (
            <button type="button" onClick={() => filter("")} aria-label="Clear the filter"
              className="mr-0.5 rounded p-1 text-fg-subtle hover:bg-overlay hover:text-fg"><X size={11} /></button>
          )}
        </div>
        {applied.trim() && <span className="tabular-nums" aria-live="polite">{shown.length} of {packets.length} shown</span>}
        {problem && <p role="status" className="basis-full text-danger">{problem}</p>}
      </div>

      <div ref={listRef} tabIndex={0} role="group" aria-label="Packets. Use the up and down arrow keys to select one."
        onKeyDown={(e) => {
          if (e.key === "ArrowDown") { move(1); e.preventDefault(); }
          if (e.key === "ArrowUp") { move(-1); e.preventDefault(); }
        }}
        className="relative max-h-72 overflow-auto font-mono text-[11.5px]">
        {shown.length === 0 ? <p className="px-3 py-6 text-center text-xs text-fg-subtle">No packets match the filter.</p> : (
          <table className="w-full border-collapse">
            <thead className="sticky top-0 z-10 bg-surface text-left text-[10px] uppercase tracking-wide text-fg-muted">
              <tr>{COLUMNS.map((h) => (
                <th key={h} className={"whitespace-nowrap border-b border-line px-2 py-1 font-semibold" +
                  (h === "Length" || h === "No." ? " text-right" : "")}>{h}</th>
              ))}</tr>
            </thead>
            <tbody>
              {shown.map((p) => (
                <PacketRow key={p.no} selected={p.no === selected} onSelect={() => setSelected(p.no)}
                  row={{
                    no: p.no, time: p.time,
                    ev: {
                      type: p.dropped === undefined ? "FrameTransmit" : "FrameDropped", reason: p.dropped, time: p.no, seq: p.no,
                      hostname: p.where, src: p.src, dst: p.dst, protocol: p.protocol, length: p.length, summary: p.info,
                    },
                  }} />
              ))}
            </tbody>
          </table>
        )}
      </div>

      <div className="border-t border-line">
        {packet ? <Details key={packet.no} packet={packet} onFilter={filter} />
          : <p className="px-3 py-2 text-xs text-fg-muted">Select a packet to see its headers.</p>}
      </div>
    </div>
  );
}

function Details({ packet, onFilter }: { packet: KeptPacket; onFilter: (text: string) => void }) {
  const [picked, setPicked] = useState<{ field: string; filter: string } | null>(null);
  const text = picked && (picked.filter ? filterFor(picked.field, picked.filter) : picked.field);
  return (
    <>
      <p className="bg-surface px-3 py-1 text-xs">
        <b className="font-semibold text-fg">Packet {packet.no}</b>
        <span className="ml-2 text-fg-muted">{packet.length} bytes, captured at {packet.where}</span>
      </p>
      <div role="tree" aria-label={`Headers of packet ${packet.no}`} className="max-h-72 overflow-auto py-1 font-mono text-[11.5px]">
        {packet.dropped !== undefined && <p className="px-3 py-0.5 font-semibold text-danger">Dropped{packet.dropped && `: ${packet.dropped}`}</p>}
        {packet.layers.map((layer, i) => (
          <TreeItem key={i} depth={0} defaultOpen={i === packet.layers.length - 1} heading picked={picked} onPick={setPicked}
            item={{ label: layer.title, value: "", field: layer.field, filter: "", children: layer.fields }} />
        ))}
      </div>
      {text && (
        <div className="flex items-center gap-2 border-t border-line bg-surface px-3 py-1 text-xs">
          <code className="min-w-0 flex-1 truncate font-mono text-fg" title={text}>{text}</code>
          <button type="button" data-ripple onClick={() => onFilter(text)}
            className="shrink-0 rounded border border-line px-2 py-0.5 text-fg hover:bg-overlay">Apply as filter</button>
        </div>
      )}
    </>
  );
}

// ── The question form ───────────────────────────────────────────────────────

export function CaptureField({ capture, error, onChange }: {
  capture: CaptureInfo | null;
  error?: string;
  onChange: (capture: CaptureInfo | null) => void;
}) {
  const confirm = useConfirm();
  const [saved, setSaved] = useState<CaptureInfo[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    listCaptures().then(setSaved).catch((err) => { setSaved([]); setProblem(errorText(err)); });
  }, []);

  async function remove(c: CaptureInfo) {
    const ok = await confirm({
      title: "Delete this capture?",
      message: `“${c.name}” goes from your saved captures. Questions that already show it keep it.`,
      confirmLabel: "Delete",
      tone: "danger",
      from: { label: "Saved captures", icon: Activity },
      to: { label: "Deleted", icon: Trash2 },
    });
    if (!ok) return;
    setProblem(null);
    try {
      await deleteCapture(c.id);
      setSaved((all) => all && all.filter((x) => x.id !== c.id));
    } catch (err) {
      setProblem(errorText(err));
    }
  }

  const own = saved ?? [];
  return (
    <div className="space-y-2">
      <label className="flex flex-col gap-1">
        <span className={LABEL}>Packet capture <span className="font-normal normal-case">(optional)</span></span>
        <select value={capture?.id ?? ""} disabled={!saved} className={FIELD}
          onChange={(e) => onChange(own.find((c) => c.id === e.target.value) ?? null)}>
          <option value="">No capture</option>
          {/* One taken from a colleague's question, or deleted from the list. */}
          {capture && !own.some((c) => c.id === capture.id) && (
            <option value={capture.id}>{capture.name} · {plural(capture.packets, "packet")}</option>
          )}
          {own.map((c) => <option key={c.id} value={c.id}>{c.name} · {plural(c.packets, "packet")}</option>)}
        </select>
      </label>
      {(problem ?? error) && <p role="alert" className="text-[11px] text-danger">{problem ?? error}</p>}
      {saved?.length === 0 && !capture && !problem && (
        <p className="text-[11px] text-fg-muted">
          You have no saved captures. Run a lab, open its Packet capture tab, and choose <b>Save for a question</b>.
        </p>
      )}
      {capture && (
        <>
          <PacketCapture from={captureHref(capture.id)} />
          <p className="text-[11px] text-fg-muted">
            Students can filter the packets and open their headers. They don&apos;t see the capture&apos;s name. To ask for a packet,
            use a fill-in field with its number.
          </p>
        </>
      )}
      {own.length > 0 && (
        <details className="group rounded-lg border border-line text-xs">
          <summary className="flex cursor-pointer list-none items-center gap-1 rounded-lg px-3 py-2 font-medium text-fg-muted hover:bg-overlay [&::-webkit-details-marker]:hidden">
            <ChevronRight size={12} className="transition-transform group-open:rotate-90" aria-hidden="true" /> Your saved captures
          </summary>
          <ul className="max-h-56 divide-y divide-line overflow-y-auto border-t border-line">
            {own.map((c) => (
              <li key={c.id} className="flex items-center gap-2 px-3 py-1.5">
                <span className="min-w-0 flex-1 truncate text-fg">{c.name}</span>
                <span className="shrink-0 text-fg-muted">{plural(c.packets, "packet")}</span>
                <button type="button" data-ripple disabled={c.id === capture?.id} onClick={() => void remove(c)}
                  aria-label={`Delete ${c.name}`} title={c.id === capture?.id ? "This question uses it" : "Delete"}
                  className="rounded p-1 text-fg-muted hover:bg-overlay hover:text-danger disabled:cursor-not-allowed disabled:opacity-40">
                  <Trash2 size={13} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}
