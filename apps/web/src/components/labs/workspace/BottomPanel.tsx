"use client";

/**
 * BottomPanel — CML-style tabbed pane under the canvas: one console tab per
 * device the user opened, the lab log (every device's syslog) and the
 * packet trace.  Consoles stay mounted while hidden so their scrollback and
 * history survive tab switches.
 *
 * The top edge resizes the panel (drag, or focus it and use the arrow keys;
 * double-click resets).  The height is remembered per browser and always
 * leaves room for the canvas.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Activity, ChevronDown, ChevronUp, Globe, Phone, ScrollText, Server, Settings2, Terminal, X } from "lucide-react";
import { DeviceTerminal } from "@/components/labs/DeviceTerminal";
import { CloudPanel } from "@/components/labs/CloudPanel";
import { GenericPanel } from "@/components/labs/generic/GenericPanel";
import { CucmPanel } from "@/components/labs/CucmPanel";
import { PhonePanel } from "@/components/labs/PhonePanel";
import { ServerServicesPanel } from "@/components/labs/ServerServicesPanel";
import { WebBrowser } from "@/components/labs/WebBrowser";
import { isGenericDevice, type DeviceNode } from "@/lib/deviceTypes";
import type { LiveState, SyslogEntry, TopologyNode, TraceEvent } from "@/lib/simulation-api";
import type { SimState } from "@/app/(dashboard)/labs/workspace/page";

export type BottomTab = "log" | "trace" | `console:${string}`;

interface BottomPanelProps {
  nodes:          DeviceNode[];
  consoles:       string[];               // device ids with an open console
  tab:            BottomTab;
  open:           boolean;
  onOpenChange:   (open: boolean) => void;
  onTabChange:    (tab: BottomTab) => void;
  onCloseConsole: (deviceId: string) => void;
  sessionId:      string | null;
  simState:       SimState;
  syslog:         SyslogEntry[];
  trace:          TraceEvent[];
  /** The running lab's live state (an IP phone's screen follows it). */
  live:           LiveState | null;
  /** A console command ran (e.g. a ping): read the new trace events now. */
  onTraceUpdate:  () => void;
  onClearTrace:   () => void;
}

const DEFAULT_HEIGHT = 280;
const MIN_HEIGHT = 140;
const CANVAS_MIN = 220;         // the canvas row keeps at least this much height
const KEY_STEP = 24;
const HEIGHT_KEY = "netlab_bottom_panel_height";

function readStoredHeight(): number {
  try {
    const v = Number(window.localStorage.getItem(HEIGHT_KEY));
    return Number.isFinite(v) && v >= MIN_HEIGHT ? v : DEFAULT_HEIGHT;
  } catch {
    return DEFAULT_HEIGHT;
  }
}

/**
 * Panel height with drag / keyboard resizing.  The maximum is whatever
 * leaves the canvas row above (the panel's previous sibling) CANVAS_MIN
 * pixels: the panel body's current height plus the canvas row's spare room.
 */
function usePanelHeight(rootRef: React.RefObject<HTMLDivElement | null>,
                        bodyRef: React.RefObject<HTMLDivElement | null>) {
  const [height, setHeight] = useState(DEFAULT_HEIGHT);
  const drag = useRef<{ y: number; h: number } | null>(null);

  const maxHeight = useCallback(() => {
    const canvasRow = rootRef.current?.previousElementSibling as HTMLElement | null;
    const body = bodyRef.current?.clientHeight ?? 0;
    const spare = canvasRow ? canvasRow.clientHeight - CANVAS_MIN : window.innerHeight / 2;
    return Math.max(MIN_HEIGHT, body + spare);
  }, [rootRef, bodyRef]);

  const clamp = useCallback((h: number) => Math.round(Math.min(maxHeight(), Math.max(MIN_HEIGHT, h))),
    [maxHeight]);

  // Restore the remembered height after mount (no SSR mismatch).
  useEffect(() => { setHeight(clamp(readStoredHeight())); }, [clamp]);

  // Keep the panel inside the window when the window shrinks.
  useEffect(() => {
    const onResize = () => setHeight((h) => clamp(h));
    window.addEventListener("resize", onResize);
    return () => window.removeEventListener("resize", onResize);
  }, [clamp]);

  const commit = useCallback((h: number) => {
    const next = clamp(h);
    setHeight(next);
    try { window.localStorage.setItem(HEIGHT_KEY, String(next)); } catch { /* storage blocked */ }
  }, [clamp]);

  const handleProps = {
    role: "separator",
    "aria-orientation": "horizontal" as const,
    "aria-label": "Resize panel",
    "aria-valuenow": height,
    "aria-valuemin": MIN_HEIGHT,
    tabIndex: 0,
    onPointerDown: (e: React.PointerEvent<HTMLDivElement>) => {
      drag.current = { y: e.clientY, h: height };
      e.currentTarget.setPointerCapture(e.pointerId);
      document.body.style.userSelect = "none";
      e.preventDefault();
    },
    onPointerMove: (e: React.PointerEvent<HTMLDivElement>) => {
      if (drag.current) setHeight(clamp(drag.current.h + (drag.current.y - e.clientY)));
    },
    onPointerUp: (e: React.PointerEvent<HTMLDivElement>) => {
      if (!drag.current) return;
      drag.current = null;
      document.body.style.userSelect = "";
      e.currentTarget.releasePointerCapture(e.pointerId);
      commit(height);
    },
    onDoubleClick: () => commit(DEFAULT_HEIGHT),
    onKeyDown: (e: React.KeyboardEvent<HTMLDivElement>) => {
      if (e.key === "ArrowUp") { commit(height + KEY_STEP); e.preventDefault(); }
      if (e.key === "ArrowDown") { commit(height - KEY_STEP); e.preventDefault(); }
    },
  };
  return { height, handleProps };
}

export function BottomPanel({
  nodes, consoles, tab, open, onOpenChange, onTabChange, onCloseConsole,
  sessionId, simState, syslog, trace, live, onTraceUpdate, onClearTrace,
}: BottomPanelProps) {
  const rootRef = useRef<HTMLDivElement>(null);
  const bodyRef = useRef<HTMLDivElement>(null);
  const { height, handleProps } = usePanelHeight(rootRef, bodyRef);
  const running = simState === "running" && !!sessionId;
  const byId = useMemo(() => new Map(nodes.map((n) => [n.id, n])), [nodes]);

  const select = (t: BottomTab) => { onTabChange(t); onOpenChange(true); };

  return (
    <div ref={rootRef} className="flex shrink-0 flex-col border-t border-line bg-panel">
      {open && (
        <div {...handleProps} title="Drag to resize · double-click to reset"
          className="h-1.5 shrink-0 cursor-row-resize touch-none border-t-2 border-transparent outline-none hover:border-accent focus-visible:border-accent" />
      )}

      {/* Tab strip */}
      <div className={"flex h-9 shrink-0 select-none items-center gap-1 overflow-x-auto bg-surface px-2 " +
        (open ? "border-b border-line" : "")}>
        {consoles.map((id) => {
          const name = String(byId.get(id)?.data.hostname ?? id);
          const key: BottomTab = `console:${id}`;
          const active = open && tab === key;
          return (
            <div key={id} className={"flex shrink-0 items-center rounded " + (active ? "bg-panel ring-1 ring-inset ring-line" : "")}>
              <button onClick={() => select(key)}
                className={"flex items-center gap-1.5 py-1 pl-2.5 pr-1 font-mono text-xs " +
                  (active ? "font-semibold text-accent" : "text-fg-muted hover:text-fg")}>
                <Terminal size={12} aria-hidden="true" /> {name}
              </button>
              <button onClick={() => onCloseConsole(id)} aria-label={`Close ${name} console`}
                className="mr-1 rounded p-0.5 text-fg-subtle hover:bg-overlay hover:text-fg">
                <X size={11} />
              </button>
            </div>
          );
        })}
        {consoles.length > 0 && <span className="mx-1 h-4 w-px shrink-0 bg-line" />}
        <TabButton active={open && tab === "log"} onClick={() => select("log")} icon={ScrollText}
          label="Lab log" count={syslog.length} />
        <TabButton active={open && tab === "trace"} onClick={() => select("trace")} icon={Activity}
          label="Packet trace" count={trace.length} />
        <div className="flex-1" />
        <button onClick={() => onOpenChange(!open)} title={open ? "Collapse" : "Expand"}
          className="flex shrink-0 items-center gap-1 rounded px-2 py-1 text-xs text-fg-muted hover:bg-overlay">
          {open ? <ChevronDown size={13} /> : <ChevronUp size={13} />}
          {open ? "Hide" : "Show"}
        </button>
      </div>

      {/* Body — consoles stay mounted (hidden) so they keep their state */}
      <div ref={bodyRef} style={{ height: open ? height : 0 }} className="relative min-h-0 overflow-hidden">
        {consoles.map((id) => {
          const node = byId.get(id);
          const visible = open && tab === `console:${id}`;
          return (
            <div key={id} className={"absolute inset-0 flex-col " + (visible ? "flex" : "hidden")}>
              {!running || !node ? (
                <Empty icon={Terminal}>
                  The lab is not running. Click <strong className="text-ok">Start</strong> to connect
                  to {String(node?.data.hostname ?? id)}.
                </Empty>
              ) : (
                <ConsolePane node={node} sessionId={sessionId!} onTraceUpdate={onTraceUpdate} live={live} />
              )}
            </div>
          );
        })}
        {open && tab === "log" && <LabLogPane entries={syslog} running={running} />}
        {open && tab === "trace" && <TracePane trace={trace} running={running} onClear={onClearTrace} />}
        {open && tab.startsWith("console:") && !consoles.includes(tab.slice(8)) && (
          <Empty icon={Terminal}>Double-click a device to open its console.</Empty>
        )}
      </div>
    </div>
  );
}

function TabButton({ active, onClick, icon: Icon, label, count }: {
  active: boolean; onClick: () => void; icon: React.ElementType; label: string; count: number;
}) {
  return (
    <button onClick={onClick}
      className={"flex shrink-0 items-center gap-1.5 rounded px-2.5 py-1 text-xs " +
        (active ? "bg-panel font-semibold text-accent ring-1 ring-inset ring-line" : "text-fg-muted hover:text-fg")}>
      <Icon size={12} aria-hidden="true" /> {label}
      {count > 0 && <span className="font-mono text-[10px] text-fg-subtle">{count}</span>}
    </button>
  );
}

function Empty({ icon: Icon, children }: { icon: React.ElementType; children: React.ReactNode }) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-2 p-6 text-center text-xs text-fg-subtle">
      <Icon size={18} aria-hidden="true" />
      <p>{children}</p>
    </div>
  );
}

function ConsolePane({ node, sessionId, onTraceUpdate, live }: {
  node: DeviceNode; sessionId: string; onTraceUpdate: () => void; live: LiveState | null;
}) {
  const topoNode: TopologyNode = {
    id: node.id,
    model: node.data.model as TopologyNode["model"],
    hostname: String(node.data.hostname ?? node.id),
    catalogId: node.data.catalogId,
    interfaces: [],
  };
  // A server opens on its Services, a CUCM on CUCM Administration, an IP
  // phone on its keypad and screen; the console stays mounted (scrollback).
  // A PC opens on its console; a PC and a server also have a web browser,
  // which stays mounted once opened (its page and history).
  const isServer = node.data.catalogId === "cisco-server";
  // The Internet cloud has no console: it shows its addresses and hosts instead.
  const isCloud = node.data.catalogId === "internet-cloud";
  const isCucm = node.data.catalogId === "cisco-cucm";
  const isPhone = node.data.catalogId === "ip-phone";
  const hasBrowser = node.data.model === "host" && !isCloud && !isCucm && !isPhone
    && !isGenericDevice(node.data.catalogId);
  const [browserOpened, setBrowserOpened] = useState(false);
  const [view, setView] = useState<"services" | "admin" | "phone" | "browser" | "console">(
    isServer ? "services" : isCucm ? "admin" : isPhone ? "phone" : "console");
  const showConsole = view === "console";
  if (isCloud) {
    return <div className="min-h-0 flex-1"><CloudPanel sessionId={sessionId} deviceId={node.id} /></div>;
  }
  // A generic switch or router, or a hub: a panel, no console.
  if (isGenericDevice(node.data.catalogId)) {
    return <div className="min-h-0 flex-1"><GenericPanel sessionId={sessionId} deviceId={node.id} /></div>;
  }
  return (
    <>
      {(isServer || isCucm || isPhone || hasBrowser) && (
        <div className="flex shrink-0 items-center gap-1 border-b border-line bg-surface px-2 py-1 text-xs">
          {isServer
            ? <ViewButton active={view === "services"} onClick={() => setView("services")} icon={Server} label="Services" />
            : isCucm
            ? <ViewButton active={!showConsole} onClick={() => setView("admin")} icon={Settings2} label="Administration" />
            : isPhone
            ? <ViewButton active={!showConsole} onClick={() => setView("phone")} icon={Phone} label="Phone" />
            : null}
          <ViewButton active={showConsole} onClick={() => setView("console")} icon={Terminal} label="Console" />
          {hasBrowser && (
            <ViewButton active={view === "browser"} icon={Globe} label="Browser"
              onClick={() => { setBrowserOpened(true); setView("browser"); }} />
          )}
        </div>
      )}
      {isServer && view === "services" && (
        <div className="min-h-0 flex-1">
          <ServerServicesPanel sessionId={sessionId} deviceId={node.id} />
        </div>
      )}
      {isCucm && !showConsole && (
        <div className="min-h-0 flex-1">
          <CucmPanel sessionId={sessionId} deviceId={node.id} />
        </div>
      )}
      {isPhone && !showConsole && (
        <div className="min-h-0 flex-1">
          <PhonePanel sessionId={sessionId} deviceId={node.id} live={live?.devices[node.id]?.phone}
            hostname={String(node.data.hostname ?? node.id)} />
        </div>
      )}
      {browserOpened && (
        <div className={"min-h-0 flex-1" + (view === "browser" ? "" : " hidden")}>
          <WebBrowser key={sessionId} sessionId={sessionId} deviceId={node.id} onLoaded={onTraceUpdate} />
        </div>
      )}
      <div className={"min-h-0 flex-1" + (showConsole ? "" : " hidden")}>
        <DeviceTerminal key={`${node.id}-${sessionId}`} sessionId={sessionId} device={topoNode}
          onCommand={onTraceUpdate} />
      </div>
    </>
  );
}

function ViewButton({ active, onClick, icon: Icon, label }: {
  active: boolean; onClick: () => void; icon: React.ElementType; label: string;
}) {
  return (
    <button onClick={onClick} aria-pressed={active}
      className={"flex items-center gap-1.5 rounded px-2.5 py-1 " +
        (active ? "bg-panel font-semibold text-accent ring-1 ring-inset ring-line" : "text-fg-muted hover:text-fg")}>
      <Icon size={12} aria-hidden="true" /> {label}
    </button>
  );
}

/** Link changes read by meaning (up green, down red); others by severity. */
function messageColor(e: SyslogEntry): string {
  if (/changed state to up$/.test(e.message)) return "text-ok";
  if (/changed state to (administratively )?down$/.test(e.message)) return "text-danger";
  return e.severity <= 3 ? "text-danger" : e.severity === 4 ? "text-warn" : "text-fg-muted";
}

function LabLogPane({ entries, running }: { entries: SyslogEntry[]; running: boolean }) {
  const [device, setDevice] = useState("");
  const endRef = useRef<HTMLDivElement>(null);
  const devices = useMemo(() => Array.from(new Set(entries.map((e) => e.hostname))).sort(), [entries]);
  const shown = device ? entries.filter((e) => e.hostname === device) : entries;
  useEffect(() => { endRef.current?.scrollIntoView({ block: "end" }); }, [shown.length]);

  if (entries.length === 0) {
    return (
      <Empty icon={ScrollText}>
        {running ? "No messages yet. Connect or shut down an interface to see link events."
                 : "Start the lab to see device logs (link up/down, configuration changes)."}
      </Empty>
    );
  }
  return (
    <div className="flex h-full flex-col">
      <div className="flex shrink-0 items-center gap-2 border-b border-overlay px-3 py-1 text-xs text-fg-muted">
        <label htmlFor="lab-log-device">Device</label>
        <select id="lab-log-device" value={device} onChange={(e) => setDevice(e.target.value)}
          className="rounded border border-line bg-panel px-1.5 py-0.5 text-xs text-fg">
          <option value="">All</option>
          {devices.map((d) => <option key={d} value={d}>{d}</option>)}
        </select>
        <span className="ml-auto">{shown.length} messages</span>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto font-mono text-[11.5px] leading-5">
        {shown.map((e) => (
          <div key={e.seq} className="flex gap-3 border-b border-surface px-3 hover:bg-surface">
            <span className="w-14 shrink-0 text-right text-fg-subtle">{e.tick}</span>
            <span className="w-20 shrink-0 truncate font-semibold text-fg">{e.hostname}</span>
            <span className={messageColor(e)}>{e.text}</span>
          </div>
        ))}
        <div ref={endRef} />
      </div>
    </div>
  );
}

const PROTOCOLS = ["ARP", "ICMP", "ICMPv6", "UDP", "DHCP", "DNS", "HTTP", "TLS", "Syslog", "TFTP", "SCCP", "SIP", "RTP", "CDP", "STP", "OSPF", "OSPFv3", "HSRP", "VRRP", "GLBP", "TCP", "SSH", "Telnet", "NTP", "TACACS+", "RADIUS", "FTP", "SNMP"] as const;
const FRAME_EVENTS = new Set(["FrameTransmit", "FrameDropped"]);

/** What an event did, in a word or two. */
function eventLabel(ev: TraceEvent): string {
  switch (ev.type) {
    case "FrameTransmit": return "sent";
    case "FrameArrival": return "received";
    case "FrameDropped": return "dropped";
    case "MACTableLearned": return "MAC learned";
    case "ARPCacheUpdated": return "ARP cached";
    default: return ev.type.replace(/([a-z])([A-Z])/g, "$1 $2");
  }
}

/**
 * Packet trace: every frame the lab carried, one row per frame sent out of
 * a port (and each drop, with its reason), like a capture on every cable.
 * Filters narrow it to one protocol; "All events" adds receptions and table
 * updates (MAC learned, ARP cached).
 */
function TracePane({ trace, running, onClear }: { trace: TraceEvent[]; running: boolean; onClear: () => void }) {
  const [protocol, setProtocol] = useState("");
  const [allEvents, setAllEvents] = useState(false);
  const endRef = useRef<HTMLDivElement>(null);
  // In tick order (a drop is recorded when the frame arrives, after frames
  // sent at the same time); sort is stable, so ties keep their order.
  const shown = useMemo(() => trace.filter((ev) =>
    (allEvents || FRAME_EVENTS.has(ev.type)) && (!protocol || ev.protocol === protocol),
  ).sort((x, y) => x.time - y.time), [trace, protocol, allEvents]);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "end" }); }, [shown.length]);

  const toolbar = (
    <div className="flex shrink-0 flex-wrap items-center gap-2 border-b border-overlay px-3 py-1 text-xs text-fg-muted">
      <label htmlFor="trace-protocol">Protocol</label>
      <select id="trace-protocol" value={protocol} onChange={(e) => setProtocol(e.target.value)}
        className="rounded border border-line bg-panel px-1.5 py-0.5 text-xs text-fg">
        <option value="">All</option>
        {PROTOCOLS.map((p) => <option key={p} value={p}>{p}</option>)}
      </select>
      <label className="flex items-center gap-1">
        <input type="checkbox" checked={allEvents} onChange={(e) => setAllEvents(e.target.checked)}
          className="accent-accent" />
        All events
      </label>
      <span className="ml-auto">{shown.length} shown</span>
      <button onClick={onClear} disabled={trace.length === 0}
        className="rounded px-2 py-0.5 hover:bg-overlay hover:text-fg disabled:opacity-40">Clear</button>
    </div>
  );

  if (trace.length === 0) {
    return (
      <div className="flex h-full flex-col">
        {toolbar}
        <Empty icon={Activity}>
          {running ? "No traffic yet. Ping, renew a DHCP lease or look up a name from a PC console."
                   : "Start the lab to capture its traffic."}
        </Empty>
      </div>
    );
  }
  return (
    <div className="flex h-full flex-col">
      {toolbar}
      <div className="min-h-0 flex-1 overflow-y-auto font-mono text-[11.5px]">
        <table className="w-full border-collapse">
          <thead className="sticky top-0 bg-surface text-left text-[10px] uppercase tracking-wide text-fg-muted">
            <tr>{["Tick", "Device", "Port", "Event", "Protocol", "Detail"].map((h) =>
              <th key={h} className="border-b border-line px-3 py-1 font-semibold">{h}</th>)}</tr>
          </thead>
          <tbody>
            {shown.map((ev, i) => {
              const dropped = ev.type === "FrameDropped";
              const detail = dropped
                ? [ev.summary, ev.reason && `— ${ev.reason}`].filter(Boolean).join(" ")
                : ev.summary
                  ?? [ev.ip_address ?? ev.target_ip ?? ev.sender_ip, ev.mac_address,
                      ev.vlan !== undefined ? `VLAN ${ev.vlan}` : undefined].filter(Boolean).join("  ");
              return (
                <tr key={`${ev.seq}-${i}`} className="border-b border-surface align-top hover:bg-surface">
                  <td className="w-14 px-3 py-0.5 text-fg-subtle">{ev.time}</td>
                  <td className="whitespace-nowrap px-3 py-0.5 text-fg">
                    {ev.hostname ?? ev.device_id ?? ev.switch_id ?? ev.src_device_id ?? ""}
                  </td>
                  <td className="whitespace-nowrap px-3 py-0.5 text-fg-muted">{ev.interface_name ?? ""}</td>
                  <td className={"whitespace-nowrap px-3 py-0.5 font-semibold " + (dropped ? "text-danger" : "text-accent")}>
                    {eventLabel(ev)}
                  </td>
                  <td className="whitespace-nowrap px-3 py-0.5 text-fg">{ev.protocol ?? ""}</td>
                  <td className={"px-3 py-0.5 " + (dropped ? "text-danger" : "text-fg-muted")}>{detail}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <div ref={endRef} />
      </div>
    </div>
  );
}
