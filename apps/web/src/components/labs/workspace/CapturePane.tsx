"use client";

/**
 * CapturePane — the lab's packet capture, Wireshark style: a packet list
 * (No., Time, Interface, Source, Destination, Protocol, Length, Info), a
 * display filter in Wireshark's syntax, and the selected packet's layers
 * (Ethernet, IP, TCP, the application) decoded field by field.
 *
 * Capture on every interface, or on one link (both directions of that
 * cable).  Drops show in red with their reason; "Device events" adds what
 * the old packet trace also showed (receptions, MAC learned, ARP cached).
 * The packets shown download as plain text with their decoded layers, and
 * instructors can save them for an exam question.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Activity, ChevronDown, ChevronRight, Download, FileQuestion, Filter as FilterIcon, X } from "lucide-react";
import { compileFilter, filterFor, FilterError, type Filter } from "@/lib/capture-filter";
import {
  exportCapture, getCapturedPacket, MAX_CAPTURE_EXPORT,
  type CaptureField, type CapturedPacket, type TraceEvent,
} from "@/lib/simulation-api";
import { useAuth } from "@/lib/auth-context";
import { SaveCaptureDialog } from "./SaveCaptureDialog";

/** One cable the capture can sit on: its two ends. */
export interface CaptureLink {
  id: string;
  label: string;
  ends: { device: string; port: string }[];
}

interface CapturePaneProps {
  trace:      TraceEvent[];
  running:    boolean;
  sessionId:  string | null;
  labName:    string | null;
  links:      CaptureLink[];
  /** The link captured on, or "" for every interface. */
  captureOn:  string;
  onCaptureOnChange: (linkId: string) => void;
  onClear:    () => void;
}

const FRAME_EVENTS = new Set(["FrameTransmit", "FrameDropped"]);
/** Timers firing (hello, forward delay): not shown as device events. */
const TIMER = /(Event|Timer|Tick)$/;

/** What a device event did, in a word or two. */
function eventLabel(ev: TraceEvent): string {
  switch (ev.type) {
    case "FrameArrival": return "received";
    case "MACTableLearned": return "MAC learned";
    case "ARPCacheUpdated": return "ARP cached";
    default: return ev.type.replace(/([A-Z]+)([A-Z][a-z])/g, "$1 $2").replace(/([a-z])([A-Z])/g, "$1 $2");
  }
}

function eventDetail(ev: TraceEvent): string {
  return ev.summary
    ?? [ev.ip_address ?? ev.target_ip ?? ev.sender_ip, ev.mac_address,
        ev.vlan !== undefined ? `VLAN ${ev.vlan}` : undefined].filter(Boolean).join("  ");
}

interface Row {
  ev: TraceEvent;
  /** Packet number (frames only). */
  no?: number;
  /** Seconds since the first captured packet. */
  time?: number;
}

const sameEnd = (ev: TraceEvent, end: { device: string; port: string }) =>
  (ev.device_id ?? ev.switch_id) === end.device
  && (ev.interface_name ?? "").toLowerCase() === end.port.toLowerCase();

export function CapturePane({
  trace, running, sessionId, labName, links, captureOn, onCaptureOnChange, onClear,
}: CapturePaneProps) {
  const link = links.find((l) => l.id === captureOn);
  const [draft, setDraft] = useState("");
  const [applied, setApplied] = useState<{ text: string; test: Filter }>({ text: "", test: () => true });
  const [showDrops, setShowDrops] = useState(true);
  const [showEvents, setShowEvents] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);
  const [saving, setSaving] = useState(false);
  const { user } = useAuth();
  const writesQuestions = user?.role === "instructor" || user?.role === "admin";

  const draftError = useMemo(() => {
    try { compileFilter(draft); return null; }
    catch (e) { return e instanceof FilterError ? e.message : "This filter is not valid."; }
  }, [draft]);

  const apply = useCallback((text: string) => {
    try {
      setApplied({ text: text.trim(), test: compileFilter(text) });
      setDraft(text);
      setNotice(null);
    } catch { /* the box shows why */ }
  }, []);

  // Captured: the capture point applied, packets numbered from 1 and timed
  // from the first.  In tick order (sort is stable: ties keep their order).
  const captured = useMemo(() => {
    const rows: Row[] = [];
    const devices = link ? new Set(link.ends.map((e) => e.device)) : null;
    let n = 0, base: number | undefined;
    for (const ev of [...trace].sort((x, y) => x.time - y.time)) {
      if (FRAME_EVENTS.has(ev.type)) {
        if (link && !link.ends.some((end) => sameEnd(ev, end))) continue;
        if (base === undefined && ev.lab_time !== undefined) base = ev.lab_time;
        rows.push({ ev, no: ++n, time: ev.lab_time !== undefined && base !== undefined ? ev.lab_time - base : undefined });
      } else if (!TIMER.test(ev.type) && (!link
        || (ev.interface_name ? link.ends.some((end) => sameEnd(ev, end))
                              : devices!.has(ev.device_id ?? ev.switch_id ?? "")))) {
        rows.push({ ev, time: ev.lab_time !== undefined && base !== undefined ? ev.lab_time - base : undefined });
      }
    }
    return rows;
  }, [trace, link]);

  const shown = useMemo(() => captured.filter(({ ev, no }) => no === undefined
    ? showEvents && !applied.text
    : (showDrops || ev.type !== "FrameDropped") && applied.test(ev.fields ?? {}),
  ), [captured, showDrops, showEvents, applied]);
  const packets = shown.filter((r) => r.no !== undefined);

  // Follow new packets unless the list was scrolled up.
  const listRef = useRef<HTMLDivElement>(null);
  const atEnd = useRef(true);
  useEffect(() => {
    const el = listRef.current;
    if (el && atEnd.current) el.scrollTop = el.scrollHeight;
  }, [shown.length]);

  // Bring the selected packet into view when it or the view changes (arrow
  // keys, the details pane opening, a new filter or capture point).
  useEffect(() => {
    listRef.current?.querySelector('tr[aria-selected="true"]')?.scrollIntoView({ block: "nearest" });
  }, [selected, applied, link, showDrops, showEvents]);

  // Clearing the capture forgets the selection.
  useEffect(() => { if (trace.length === 0) setSelected(null); }, [trace.length]);

  const moveSelection = (step: number) => {
    const i = packets.findIndex((r) => r.ev.seq === selected);
    const next = packets[Math.min(packets.length - 1, Math.max(0, i < 0 ? 0 : i + step))];
    if (next) setSelected(next.ev.seq);
  };

  const download = async () => {
    if (!sessionId || packets.length === 0) return;
    if (packets.length > MAX_CAPTURE_EXPORT) {
      setNotice(`Download at most ${MAX_CAPTURE_EXPORT.toLocaleString()} packets: narrow them with a filter.`);
      return;
    }
    setExporting(true);
    setNotice(null);
    try {
      const where = link ? ` on ${link.label}` : "";
      const title = `${labName ?? "Lab"}: packet capture${where}${applied.text ? ` (filter: ${applied.text})` : ""}`;
      const text = await exportCapture(sessionId, title,
        packets.map((r) => ({ seq: r.ev.seq, no: r.no!, time: Math.max(0, r.time ?? 0) })));
      const url = URL.createObjectURL(new Blob([text], { type: "text/plain;charset=utf-8" }));
      const a = document.createElement("a");
      a.href = url;
      a.download = `${(labName ?? "lab").replace(/[^\w-]+/g, "-").replace(/^-|-$/g, "") || "lab"}-capture.txt`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    } catch (e) {
      setNotice((e as { error?: { message?: string } })?.error?.message ?? "The capture could not be downloaded.");
    } finally {
      setExporting(false);
    }
  };

  const selectedRow = selected === null ? undefined : captured.find((r) => r.ev.seq === selected && r.no !== undefined);
  const invalid = draft.trim() !== "" && draftError !== null;

  return (
    <div className="flex h-full flex-col">
      {/* Toolbar */}
      <div className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 border-b border-overlay px-3 py-1 text-xs text-fg-muted">
        <label className="flex items-center gap-1.5">
          <span>Capture on</span>
          <select value={link ? link.id : ""} onChange={(e) => { onCaptureOnChange(e.target.value); setSelected(null); }}
            className="max-w-[16rem] rounded border border-line bg-panel px-1.5 py-0.5 text-xs text-fg">
            <option value="">All interfaces</option>
            {links.map((l) => <option key={l.id} value={l.id}>{l.label}</option>)}
          </select>
        </label>
        <form className="flex min-w-[14rem] flex-1 items-center gap-1"
          onSubmit={(e) => { e.preventDefault(); if (!invalid) apply(draft); }}>
          <div className={"flex flex-1 items-center rounded border bg-panel " +
            (invalid ? "border-danger" : draft.trim() && draft.trim() === applied.text ? "border-ok" : "border-line")}>
            <FilterIcon size={12} className="ml-1.5 shrink-0 text-fg-subtle" aria-hidden="true" />
            <input value={draft} onChange={(e) => setDraft(e.target.value)} spellCheck={false}
              aria-label="Display filter" aria-invalid={invalid} title={invalid ? draftError ?? "" : undefined}
              placeholder="Display filter, e.g. icmp, ip.addr == 192.168.1.10, tcp.port == 23"
              className="min-w-0 flex-1 bg-transparent px-1.5 py-0.5 font-mono text-xs text-fg outline-none placeholder:text-fg-subtle" />
            <button type="button" onClick={() => apply("")} aria-label="Clear the filter" tabIndex={draft ? 0 : -1}
              className={"mr-0.5 rounded p-0.5 text-fg-subtle hover:bg-overlay hover:text-fg " + (draft ? "" : "invisible")}>
              <X size={11} />
            </button>
          </div>
          <button type="submit" disabled={invalid} data-ripple
            className="rounded border border-line px-2 py-0.5 text-fg hover:bg-overlay disabled:opacity-40">Apply</button>
        </form>
        <label className="flex items-center gap-1">
          <input type="checkbox" checked={showDrops} onChange={(e) => setShowDrops(e.target.checked)} className="accent-accent" />
          Drops
        </label>
        <label className="flex items-center gap-1" title="Receptions, MAC addresses learned, ARP entries cached">
          <input type="checkbox" checked={showEvents} onChange={(e) => setShowEvents(e.target.checked)} className="accent-accent" />
          Device events
        </label>
        <span className="ml-auto min-w-[8.5rem] whitespace-nowrap text-right">
          {applied.text || !showDrops
            ? `${packets.length} of ${captured.filter((r) => r.no !== undefined).length} packets`
            : `${packets.length} packets`}
        </span>
        <button onClick={() => void download()} disabled={!running || !sessionId || packets.length === 0 || exporting}
          data-ripple title="Download the packets shown, with their decoded layers, as a text file"
          className="flex items-center gap-1 rounded px-2 py-0.5 hover:bg-overlay hover:text-fg disabled:opacity-40">
          <Download size={12} aria-hidden="true" /> {exporting ? "Preparing…" : "Download as text"}
        </button>
        {writesQuestions && (
          <button onClick={() => setSaving(true)} disabled={!running || !sessionId || packets.length === 0}
            data-ripple title="Keep the packets shown, to show them with an exam question"
            className="flex items-center gap-1 rounded px-2 py-0.5 hover:bg-overlay hover:text-fg disabled:opacity-40">
            <FileQuestion size={12} aria-hidden="true" /> Save for a question
          </button>
        )}
        <button onClick={onClear} disabled={trace.length === 0} data-ripple
          className="rounded px-2 py-0.5 hover:bg-overlay hover:text-fg disabled:opacity-40">Clear</button>
      </div>
      {saving && sessionId && (
        <SaveCaptureDialog sessionId={sessionId} onClose={() => setSaving(false)}
          suggestedName={[labName ?? "Lab", link?.label, applied.text].filter(Boolean).join(", ")}
          seqs={packets.map((r) => r.ev.seq)} drops={packets.filter((r) => r.ev.type === "FrameDropped").length} />
      )}
      {(invalid || notice) && (
        <p role="status" className={"shrink-0 border-b border-overlay px-3 py-0.5 text-xs " + (invalid ? "text-danger" : "text-warn")}>
          {invalid ? draftError : notice}
        </p>
      )}

      {trace.length === 0 ? (
        <Empty>
          {running ? "No traffic yet. Ping, renew a DHCP lease or look up a name from a PC console."
                   : "Start the lab to capture its traffic."}
        </Empty>
      ) : (
        <div className="flex min-h-0 flex-1 flex-col lg:flex-row">
          {/* Packet list */}
          <div ref={listRef} tabIndex={0} aria-label="Packets"
            onScroll={(e) => {
              const el = e.currentTarget;
              atEnd.current = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
            }}
            onKeyDown={(e) => {
              if (e.key === "ArrowDown") { moveSelection(1); e.preventDefault(); }
              if (e.key === "ArrowUp") { moveSelection(-1); e.preventDefault(); }
              if (e.key === "Escape") setSelected(null);
            }}
            className={"min-h-0 overflow-auto font-mono text-[11.5px] outline-none " +
              (selectedRow ? "basis-1/2 lg:basis-3/5" : "flex-1")}>
            {shown.length === 0 ? (
              <Empty>No packets match. Change the filter or the capture point.</Empty>
            ) : (
              <table className="w-full border-collapse">
                <thead className="sticky top-0 z-10 bg-surface text-left text-[10px] uppercase tracking-wide text-fg-muted">
                  <tr>{["No.", "Time", "Interface", "Source", "Destination", "Protocol", "Length", "Info"].map((h) =>
                    <th key={h} className={"whitespace-nowrap border-b border-line px-2 py-1 font-semibold" +
                      (h === "Length" || h === "No." ? " text-right" : "")}>{h}</th>)}</tr>
                </thead>
                <tbody>
                  {shown.map((row, i) => (
                    <PacketRow key={`${row.ev.seq}-${i}`} row={row} selected={row.no !== undefined && row.ev.seq === selected}
                      onSelect={() => row.no !== undefined && setSelected(row.ev.seq)} />
                  ))}
                </tbody>
              </table>
            )}
          </div>

          {/* Packet details */}
          {selectedRow && (
            <PacketDetails key={selectedRow.ev.seq} row={selectedRow} sessionId={running ? sessionId : null}
              onApply={apply} onClose={() => setSelected(null)} />
          )}
        </div>
      )}
    </div>
  );
}

export function PacketRow({ row, selected, onSelect }: { row: Row; selected: boolean; onSelect: () => void }) {
  const { ev, no, time } = row;
  const where = [ev.hostname ?? ev.device_id ?? ev.switch_id ?? "", ev.interface_name ?? ""].filter(Boolean).join(" ");
  const timeCell = time === undefined ? "" : Math.max(0, time).toFixed(6);
  if (no === undefined) {
    return (
      <tr className="border-b border-surface text-fg-subtle">
        <td className="px-2 py-0.5" />
        <td className="whitespace-nowrap px-2 py-0.5">{timeCell}</td>
        <td className="whitespace-nowrap px-2 py-0.5">{where}</td>
        <td colSpan={2} className="px-2 py-0.5" />
        <td className="whitespace-nowrap px-2 py-0.5">{ev.protocol ?? ""}</td>
        <td className="px-2 py-0.5" />
        <td className="whitespace-nowrap px-2 py-0.5">
          <span className="font-semibold">{eventLabel(ev)}</span> {eventDetail(ev)}
        </td>
      </tr>
    );
  }
  const dropped = ev.type === "FrameDropped";
  return (
    <tr onClick={onSelect} aria-selected={selected}
      className={"cursor-pointer border-b border-surface align-top " +
        (selected ? "bg-accent-subtle" : dropped ? "bg-danger/10 hover:bg-danger/15" : "hover:bg-surface")}>
      <td className="px-2 py-0.5 text-right text-fg-subtle">{no}</td>
      <td className="whitespace-nowrap px-2 py-0.5 text-fg-muted">{timeCell}</td>
      <td className="whitespace-nowrap px-2 py-0.5 text-fg-muted">{where}</td>
      <td className="whitespace-nowrap px-2 py-0.5 text-fg">{ev.src ?? ""}</td>
      <td className="whitespace-nowrap px-2 py-0.5 text-fg">{ev.dst ?? ""}</td>
      <td className="whitespace-nowrap px-2 py-0.5 font-semibold text-fg">{ev.protocol ?? ""}</td>
      <td className="px-2 py-0.5 text-right text-fg-muted">{ev.length ?? ""}</td>
      <td className={"whitespace-nowrap px-2 py-0.5 " + (dropped ? "text-danger" : "text-fg-muted")}>
        {ev.summary ?? ""}{dropped && <span className="font-semibold">{` (dropped${ev.reason ? `: ${ev.reason}` : ""})`}</span>}
      </td>
    </tr>
  );
}

/** The selected packet's layers, loaded from the running lab. */
function PacketDetails({ row, sessionId, onApply, onClose }: {
  row: Row; sessionId: string | null; onApply: (filter: string) => void; onClose: () => void;
}) {
  const seq = row.ev.seq;
  const [packet, setPacket] = useState<CapturedPacket | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [picked, setPicked] = useState<{ field: string; filter: string } | null>(null);
  const pickedFilter = picked ? (picked.filter ? filterFor(picked.field, picked.filter) : picked.field) : "";

  useEffect(() => {
    if (!sessionId) return;
    let live = true;
    getCapturedPacket(sessionId, seq)
      .then((p) => { if (live) setPacket(p); })
      .catch((e: { error?: { message?: string } }) => {
        if (live) setError(e?.error?.message ?? "This packet could not be loaded.");
      });
    return () => { live = false; };
  }, [sessionId, seq]);

  return (
    <div className="flex min-h-0 basis-1/2 flex-col border-t border-line lg:basis-2/5 lg:border-l lg:border-t-0">
      <div className="flex shrink-0 items-center gap-2 border-b border-overlay bg-surface px-3 py-1 text-xs">
        <span className="font-semibold text-fg">Packet {row.no}</span>
        <span className="truncate text-fg-muted">{row.ev.length} bytes{packet?.where ? `, captured at ${packet.where}` : ""}</span>
        <button onClick={onClose} aria-label="Close the packet details"
          className="ml-auto rounded p-0.5 text-fg-subtle hover:bg-overlay hover:text-fg">
          <X size={12} />
        </button>
      </div>
      <div className="min-h-0 flex-1 overflow-auto py-1 font-mono text-[11.5px]">
        {!sessionId ? <p className="px-3 py-2 text-fg-subtle">Start the lab to decode its packets.</p>
          : error ? <p className="px-3 py-2 text-danger">{error}</p>
          : !packet ? <p className="px-3 py-2 text-fg-subtle">Decoding…</p>
          : (
            <>
              {packet.dropped && (
                <p className="px-3 py-0.5 font-semibold text-danger">Dropped: {packet.dropped}</p>
              )}
              {packet.layers.map((layer, i) => (
                <TreeItem key={i} depth={0} defaultOpen={i === packet.layers.length - 1}
                  item={{ label: layer.title, value: "", field: layer.field, filter: "", children: layer.fields }}
                  picked={picked} onPick={setPicked} heading />
              ))}
            </>
          )}
      </div>
      <div className="flex shrink-0 items-center gap-2 border-t border-overlay bg-surface px-3 py-1 text-xs text-fg-muted">
        {picked ? (
          <>
            <code className="truncate font-mono text-fg" title={pickedFilter}>{pickedFilter}</code>
            <button data-ripple onClick={() => onApply(pickedFilter)}
              className="ml-auto shrink-0 rounded border border-line px-2 py-0.5 text-fg hover:bg-overlay">
              Apply as filter
            </button>
          </>
        ) : <span>Select a field to filter on it.</span>}
      </div>
    </div>
  );
}

export function TreeItem({ item, depth, defaultOpen = false, picked, onPick, heading = false }: {
  item: CaptureField; depth: number; defaultOpen?: boolean; heading?: boolean;
  picked: { field: string; filter: string } | null;
  onPick: (p: { field: string; filter: string } | null) => void;
}) {
  const kids = item.children ?? [];
  const [open, setOpen] = useState(defaultOpen);
  const isPicked = !!item.field && picked?.field === item.field && picked.filter === (item.filter ?? "");
  const choose = () => {
    if (kids.length) setOpen((o) => !o);
    onPick(item.field ? { field: item.field, filter: item.filter ?? "" } : null);
  };
  const text = heading ? item.label : item.value === "" ? item.label : `${item.label}: ${item.value}`;
  return (
    <>
      <div role="treeitem" aria-expanded={kids.length ? open : undefined} aria-selected={isPicked}
        title={item.field ? `${item.field}${item.filter ? ` == ${item.filter}` : ""}` : undefined}
        onClick={choose} tabIndex={0}
        onKeyDown={(e) => { if (e.key === "Enter" || e.key === " ") { choose(); e.preventDefault(); } }}
        style={{ paddingLeft: 8 + depth * 14 }}
        className={"flex cursor-default items-start gap-1 pr-3 " +
          (isPicked ? "bg-accent-subtle " : "hover:bg-surface ") + (heading ? "font-semibold text-fg" : "text-fg-muted")}>
        <span className="mt-0.5 w-3 shrink-0 text-fg-subtle">
          {kids.length ? (open ? <ChevronDown size={11} /> : <ChevronRight size={11} />) : null}
        </span>
        <span className="whitespace-pre-wrap break-all">{text}</span>
      </div>
      {open && kids.map((k, i) => (
        <TreeItem key={i} item={k} depth={depth + 1} picked={picked} onPick={onPick} />
      ))}
    </>
  );
}

function Empty({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-xs text-fg-subtle">
      <Activity size={18} aria-hidden="true" />
      <p>{children}</p>
    </div>
  );
}
