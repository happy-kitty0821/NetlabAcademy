"use client";

/**
 * FlowNodes — CML-style device nodes for the lab canvas.
 *
 * Each device is a flat icon tile (white glyph on a solid tile) with its
 * label underneath, like the Cisco Modeling Labs workbench:
 *
 *  - a state badge on the tile's corner: grey square = stopped, green
 *    check = started (the lab is running), amber = booting (power cycle,
 *    reload, boot loader);
 *  - while the lab runs, the label and a host's address follow the live
 *    simulation (a hostname or address changed in the console, an address
 *    from DHCP), not the lab document;
 *  - links attach to the centre of the tile (see FlowEdge), so a node has
 *    no visible ports.  Hovering a node shows a small connector on the
 *    tile's right edge: drag it onto another device to create a link.
 *    Dropping anywhere on the other device's tile connects to it.
 */

import { createContext, useContext } from "react";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import { BellRing, PhoneCall } from "lucide-react";
import type { DeviceNode } from "@/lib/deviceTypes";
import type { LiveDevice, LiveLink, LiveState } from "@/lib/simulation-api";

/** Size of the icon tile, in px.  FlowEdge uses it to find the tile centre. */
export const NODE_TILE = 52;

export type DeviceKind = "router" | "switch-l2" | "switch-l3" | "pc" | "laptop" | "server" | "cucm" | "phone" | "cloud" | "hub";

// A hub's tile is the switches' colour.
const TILE_COLOR: Record<Exclude<DeviceKind, "hub">, string> = {
  "router":    "#1f4f82",
  "switch-l2": "#1f4f82",
  "switch-l3": "#1f4f82",
  "pc":        "#3e6a96",
  "laptop":    "#3e6a96",
  "server":    "#3e6a96",
  "cucm":      "#1f4f82",
  "phone":     "#3e6a96",
  "cloud":     "#1f4f82",
};

const C = {
  label:    "var(--text-primary)",
  sub:      "var(--text-secondary)",
  warn:     "var(--status-warning)",
  selected: "var(--accent-primary)",
  started:  "var(--status-success)",
  stopped:  "var(--text-muted)",
};

/** True while the lab simulation is running (drives the node state badge). */
export const LabRunningContext = createContext(false);

/** The running lab's live state (null while stopped or not loaded yet). */
export const LiveStateContext = createContext<LiveState | null>(null);

export function useLiveDevice(id: string): LiveDevice | undefined {
  return useContext(LiveStateContext)?.devices[id];
}

export function useLiveLink(id: string): LiveLink | undefined {
  return useContext(LiveStateContext)?.links[id];
}

// ── Glyphs (white line art on the tile, 40×40 grid) ───────────────────────────

const STROKE = {
  stroke: "#ffffff", strokeWidth: 2.2, fill: "none",
  strokeLinecap: "round" as const, strokeLinejoin: "round" as const,
};

function Arrow({ x1, y1, x2, y2 }: { x1: number; y1: number; x2: number; y2: number }) {
  // Line from (x1,y1) with an arrow head at (x2,y2).
  const a = Math.atan2(y2 - y1, x2 - x1);
  const h = 4.2;
  const p1 = [x2 - h * Math.cos(a - 0.6), y2 - h * Math.sin(a - 0.6)];
  const p2 = [x2 - h * Math.cos(a + 0.6), y2 - h * Math.sin(a + 0.6)];
  return (
    <>
      <line x1={x1} y1={y1} x2={x2} y2={y2} {...STROKE} />
      <polyline points={`${p1[0]},${p1[1]} ${x2},${y2} ${p2[0]},${p2[1]}`} {...STROKE} />
    </>
  );
}

function GlyphPaths({ kind }: { kind: DeviceKind }) {
  switch (kind) {
    case "router":
      // Ring with two arrows in and two arrows out.
      return (
        <>
          <circle cx="20" cy="20" r="13" {...STROKE} />
          <Arrow x1={20} y1={20} x2={27.5} y2={12.5} />
          <Arrow x1={20} y1={20} x2={12.5} y2={27.5} />
          <Arrow x1={12} y1={12} x2={17.5} y2={17.5} />
          <Arrow x1={28} y1={28} x2={22.5} y2={22.5} />
        </>
      );
    case "switch-l2":
      // Four lanes, alternating direction.
      return (
        <>
          <Arrow x1={9}  y1={11} x2={30} y2={11} />
          <Arrow x1={31} y1={17} x2={10} y2={17} />
          <Arrow x1={9}  y1={23} x2={30} y2={23} />
          <Arrow x1={31} y1={29} x2={10} y2={29} />
        </>
      );
    case "switch-l3":
      // Multilayer switch: switching lanes in a box, crossed by routing arrows.
      return (
        <>
          <rect x="6" y="7" width="28" height="26" rx="3" {...STROKE} />
          <Arrow x1={11} y1={13} x2={29} y2={13} />
          <Arrow x1={29} y1={27} x2={11} y2={27} />
          <Arrow x1={14} y1={24} x2={26} y2={16.5} />
        </>
      );
    case "laptop":
      return (
        <>
          <rect x="10" y="10" width="20" height="14" rx="1.5" {...STROKE} />
          <path d="M6 29 L9 25 L31 25 L34 29 Z" {...STROKE} />
        </>
      );
    case "server":
      return (
        <>
          {[8, 17, 26].map((y) => (
            <g key={y}>
              <rect x="10" y={y} width="20" height="7" rx="1.5" {...STROKE} />
              <circle cx="14" cy={y + 3.5} r="0.9" fill="#ffffff" />
            </g>
          ))}
        </>
      );
    case "cucm":
      // A call server: two rack units under a handset.
      return (
        <>
          <path d="M11 12 Q20 4 29 12 L27.5 15 L23.5 14 L23.5 12.3 Q20 11 16.5 12.3 L16.5 14 L12.5 15 Z" {...STROKE} />
          {[19, 27].map((y) => (
            <g key={y}>
              <rect x="9" y={y} width="22" height="6" rx="1.5" {...STROKE} />
              <circle cx="13" cy={y + 3} r="0.9" fill="#ffffff" />
              <line x1="19" y1={y + 3} x2="27" y2={y + 3} stroke="#ffffff" strokeWidth="1" />
            </g>
          ))}
        </>
      );
    case "phone":
      // A desk phone: handset on top, body with a keypad.
      return (
        <>
          <path d="M9 14 Q20 6 31 14 L29 18 L24 16.5 L24 14.5 Q20 13 16 14.5 L16 16.5 L11 18 Z" {...STROKE} />
          <rect x="11" y="20" width="18" height="12" rx="2" {...STROKE} />
          {[15, 20, 25].flatMap((x) => [24, 28].map((y) => (
            <circle key={`${x}-${y}`} cx={x} cy={y} r="1" fill="#ffffff" />
          )))}
        </>
      );
    case "cloud":
      // A cloud with a globe meridian line through it.
      return (
        <>
          <path d="M12 29 Q6 29 6 24 Q6 19 11.5 19 Q12 12 19 12 Q25 12 27 17 Q34 17 34 23 Q34 29 28 29 Z" {...STROKE} />
          <line x1="12" y1="24" x2="28" y2="24" stroke="#ffffff" strokeWidth="1" />
          <ellipse cx="20" cy="22" rx="3.5" ry="6" fill="none" stroke="#ffffff" strokeWidth="1" />
        </>
      );
    case "hub":
      // A repeater: one shared line, every port on it, frames out both ways.
      return (
        <>
          <rect x="6" y="12" width="28" height="16" rx="3" {...STROKE} />
          <line x1="10" y1="20" x2="30" y2="20" stroke="#ffffff" strokeWidth="1.4" />
          {[12, 17.3, 22.6, 28].map((x) => (
            <circle key={x} cx={x} cy="20" r="1.6" fill="#ffffff" />
          ))}
          <Arrow x1={14} y1={8} x2={8} y2={8} />
          <Arrow x1={26} y1={8} x2={32} y2={8} />
        </>
      );
    case "pc":
    default:
      return (
        <>
          <rect x="8" y="8" width="24" height="17" rx="1.5" {...STROKE} />
          <line x1="20" y1="25" x2="20" y2="30" {...STROKE} />
          <line x1="13" y1="31" x2="27" y2="31" {...STROKE} />
        </>
      );
  }
}

/** A device icon tile, also used by the device palette. */
export function DeviceTile({ kind, size = NODE_TILE }: { kind: DeviceKind; size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 40 40" aria-hidden="true" style={{ display: "block" }}>
      <rect x="0" y="0" width="40" height="40" rx="9" fill={TILE_COLOR[kind === "hub" ? "switch-l2" : kind]} />
      <GlyphPaths kind={kind} />
    </svg>
  );
}

// ── State badge ───────────────────────────────────────────────────────────────

function StateBadge({ booting }: { booting?: boolean }) {
  const running = useContext(LabRunningContext);
  const label = !running ? "Stopped" : booting ? "Booting" : "Started";
  return (
    <span
      title={label}
      aria-label={label}
      style={{
        position: "absolute", top: -6, right: -6, width: 16, height: 16, borderRadius: "50%",
        background: !running ? C.stopped : booting ? C.warn : C.started, border: "2px solid #ffffff",
        display: "flex", alignItems: "center", justifyContent: "center",
        transition: "background 0.2s",
      }}
    >
      <svg width="8" height="8" viewBox="0 0 8 8" aria-hidden="true">
        {!running
          ? <rect x="1.8" y="1.8" width="4.4" height="4.4" rx="0.6" fill="#fff" />
          : booting
            ? <path d="M4 1.2 V3.6 M2.1 2.3 A2.6 2.6 0 1 0 5.9 2.3" fill="none" stroke="#fff"
                strokeWidth="1.4" strokeLinecap="round" />
            : <polyline points="1.2,4.2 3.2,6 6.8,1.8" fill="none" stroke="#fff" strokeWidth="1.6"
                strokeLinecap="round" strokeLinejoin="round" />}
      </svg>
    </span>
  );
}

// ── Node ──────────────────────────────────────────────────────────────────────

const centreHandle: React.CSSProperties = {
  left: "50%", top: "50%", width: 1, height: 1, minWidth: 1, minHeight: 1,
  border: 0, background: "transparent", pointerEvents: "none",
  transform: "translate(-50%, -50%)",
};

function DeviceNodeView({ kind, label, sub, subTone, selected, booting }: {
  kind: DeviceKind; label: string; sub?: string; subTone?: "warn"; selected?: boolean; booting?: boolean;
}) {
  return (
    <div className="lab-node" style={{
      display: "flex", flexDirection: "column", alignItems: "center", userSelect: "none",
    }}>
      <div className="lab-node-tile" style={{
        position: "relative", width: NODE_TILE, height: NODE_TILE, borderRadius: 12,
        boxShadow: selected
          ? `0 0 0 2px #ffffff, 0 0 0 4px ${C.selected}`
          : "0 1px 3px rgba(31,35,40,0.25)",
        transition: "box-shadow 0.15s",
      }}>
        <DeviceTile kind={kind} />
        <StateBadge booting={booting} />
        {/* Link anchor and drop target: the tile centre (never starts a drag). */}
        <Handle id="c" type="source" position={Position.Top}
          isConnectableStart={false} style={centreHandle} />
        {/* Hover connector: drag from here to another device to link them. */}
        <Handle id="link" type="source" position={Position.Right}
          className="lab-connector" title="Drag to another device to connect" />
      </div>
      <div style={{
        marginTop: 6, padding: "0 4px", borderRadius: 3, background: "rgba(255,255,255,0.85)",
        fontSize: 12, fontWeight: 600, lineHeight: "16px", color: C.label, whiteSpace: "nowrap",
      }}>
        {label}
      </div>
      {sub && (
        <div style={{
          padding: "0 4px", borderRadius: 3, background: "rgba(255,255,255,0.85)",
          fontSize: 10, lineHeight: "14px", whiteSpace: "nowrap",
          fontFamily: "ui-monospace, SFMono-Regular, Menlo, monospace",
          color: subTone === "warn" ? C.warn : C.sub,
        }}>
          {sub}
        </div>
      )}
    </div>
  );
}

function hostSub(data: DeviceNode["data"], live?: LiveDevice): { sub: string; subTone?: "warn" } {
  // While the lab runs, the address the host has now (console or DHCP).
  const ip = live ? (live.ip ?? "") : data.ip ? String(data.ip) : "";
  // An unaddressed PC is fine (it can be set from its console), so this is
  // a plain note, not a warning.
  if (!ip.includes("/")) return { sub: "no IP" };
  if (live?.autoconfigured) return { sub: `${ip} (no DHCP)`, subTone: "warn" };
  return { sub: live?.dhcp ? `${ip} (DHCP)` : ip };
}

/** Props every device tile shares: live hostname, booting badge, selection. */
function useTile(id: string, data: DeviceNode["data"], fallback: string, selected?: boolean) {
  const live = useLiveDevice(id);
  return {
    live,
    common: {
      label: String(live?.hostname || data.hostname || fallback),
      booting: live?.booting,
      selected,
    },
  };
}

// ── Exported node components ──────────────────────────────────────────────────

export function PcNode({ id, data, selected }: NodeProps<DeviceNode>) {
  const { live, common } = useTile(id, data, "PC", selected);
  return <DeviceNodeView kind="pc" {...common} {...hostSub(data, live)} />;
}

export function LaptopNode({ id, data, selected }: NodeProps<DeviceNode>) {
  const { live, common } = useTile(id, data, "Laptop", selected);
  return <DeviceNodeView kind="laptop" {...common} {...hostSub(data, live)} />;
}

export function ServerNode({ id, data, selected }: NodeProps<DeviceNode>) {
  const { live, common } = useTile(id, data, "Server", selected);
  return <DeviceNodeView kind="server" {...common} {...hostSub(data, live)} />;
}

/** A CUCM: its address, then how many phones are registered while the lab runs. */
export function CucmNode({ id, data, selected }: NodeProps<DeviceNode>) {
  const { live, common } = useTile(id, data, "CUCM", selected);
  const sub = hostSub(data, live);
  const cucm = live?.cucm;
  if (cucm && live?.ip) {
    const ip = live.ip.split("/")[0];
    return <DeviceNodeView kind="cucm" {...common} sub={`${ip} · ${cucm.registered}/${cucm.phones} phones`} />;
  }
  return <DeviceNodeView kind="cucm" {...common} {...sub} />;
}

/** The Internet cloud: how many ISP ports it has in use. */
export function CloudNode({ id, data, selected }: NodeProps<DeviceNode>) {
  const { live, common } = useTile(id, data, "Internet", selected);
  const ports = live?.cloud?.ports.filter((p) => p.address).length;
  return <DeviceNodeView kind="cloud" {...common} sub={ports ? `ISP · ${ports} port${ports === 1 ? "" : "s"}` : "ISP"} />;
}

/** An IP phone: its address and voice VLAN while the lab runs. */
export function PhoneNode({ id, data, selected }: NodeProps<DeviceNode>) {
  const { live, common } = useTile(id, data, "Phone", selected);
  let sub: { sub: string; subTone?: "warn" } = { sub: "DHCP" };
  const phone = live?.phone;
  if (phone) {
    const vlan = typeof phone.voice_vlan === "number" ? ` · VLAN ${phone.voice_vlan}` : "";
    const line = phone.lines[0]?.number;
    sub = !live.ip
      ? (phone.dhcp === "no answer" ? { sub: `no DHCP answer${vlan}`, subTone: "warn" }
        : { sub: `no IP${vlan}` })
      : line && phone.registration === "registered" ? { sub: `ext ${line} · ${live.ip}` }
      : { sub: `${live.ip}${vlan}` };
  }
  const ringing = phone?.state === "ringing";
  return (
    <div className="relative">
      <DeviceNodeView kind="phone" {...common} {...sub} />
      {ringing && (
        <span role="status" aria-label="Ringing"
          className="phone-ring absolute -right-1 -top-1 flex h-5 w-5 items-center justify-center rounded-full bg-accent text-white shadow">
          <BellRing size={11} aria-hidden="true" />
        </span>
      )}
      {phone?.state === "connected" && (
        <span role="status" aria-label="In a call"
          className="absolute -right-1 -top-1 flex h-5 w-5 items-center justify-center rounded-full bg-ok text-white shadow">
          <PhoneCall size={11} aria-hidden="true" />
        </span>
      )}
    </div>
  );
}

export function Switch2960Node({ id, data, selected }: NodeProps<DeviceNode>) {
  const { common } = useTile(id, data, "SW1", selected);
  return <DeviceNodeView kind="switch-l2" {...common} />;
}

/** A Catalyst 9500: its management / routing address while the lab runs. */
export function Switch9500Node({ id, data, selected }: NodeProps<DeviceNode>) {
  const { common } = useTile(id, data, "MLS1", selected);
  return <DeviceNodeView kind="switch-l3" {...common} />;
}

export function Router2911Node({ id, data, selected }: NodeProps<DeviceNode>) {
  const { common } = useTile(id, data, "R1", selected);
  return <DeviceNodeView kind="router" {...common} />;
}

/** A hub: its port count. */
export function HubNode({ id, data, selected }: NodeProps<DeviceNode>) {
  const { common } = useTile(id, data, "Hub1", selected);
  return <DeviceNodeView kind="hub" {...common} sub={`Hub · ${data.ports ?? 8} ports`} />;
}

/** A generic (vendor-neutral) switch: set up from its panel. */
export function GenericSwitchNode({ id, data, selected }: NodeProps<DeviceNode>) {
  const { common } = useTile(id, data, "SW1", selected);
  return <DeviceNodeView kind="switch-l2" {...common} sub="Generic switch" />;
}

/** A generic (vendor-neutral) router: set up from its panel. */
export function GenericRouterNode({ id, data, selected }: NodeProps<DeviceNode>) {
  const { common } = useTile(id, data, "R1", selected);
  return <DeviceNodeView kind="router" {...common} sub="Generic router" />;
}

export const nodeTypes = {
  "cisco-pc":     PcNode,
  "cisco-laptop": LaptopNode,
  "cisco-server": ServerNode,
  "cisco-cucm":   CucmNode,
  "ip-phone":     PhoneNode,
  "internet-cloud": CloudNode,
  "cisco-2960":   Switch2960Node,
  "cisco-9500":   Switch9500Node,
  "cisco-9300":   Switch9500Node,     // same tile: a multilayer switch
  "cisco-2911":   Router2911Node,
  "cisco-isr4331":  Router2911Node,   // same tile: a router
  "cisco-asr1001x": Router2911Node,
  "generic-switch": GenericSwitchNode,
  "generic-router": GenericRouterNode,
  "generic-hub":    HubNode,
} as const;
