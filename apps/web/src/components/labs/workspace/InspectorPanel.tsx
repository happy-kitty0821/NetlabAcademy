"use client";

/**
 * InspectorPanel — CML-style context pane on the right of the canvas.
 *
 *  - Nothing selected: the lab (devices, cables, how to cable).
 *  - A device: summary, Console / Edit actions, and every port with the
 *    device it connects to and, while running, its live link state.
 *  - A cable: both ends, live state of each end, and Unplug.
 */

import { useEffect, useMemo, useState } from "react";
import type { Edge } from "@xyflow/react";
import { Activity, Cable, ChevronRight, Globe, Pencil, Settings2, Terminal, Trash2 } from "lucide-react";
import type { DeviceNode } from "@/lib/deviceTypes";
import { DEFAULT_DEVICE_CATALOG, isGenericDevice } from "@/lib/deviceTypes";
import { cablePorts, portOn, usedPorts } from "@/lib/edgeLabels";
import { getDeviceState, type DeviceState, type LiveState } from "@/lib/simulation-api";
import { LINK_STYLE } from "@/components/labs/FlowEdge";
import { savedConfigLines } from "@/lib/savedConfigs";
import type { SimState } from "@/app/(dashboard)/labs/workspace/page";

export type Selection = { kind: "lab" } | { kind: "node"; id: string } | { kind: "edge"; id: string };

interface InspectorProps {
  selection:     Selection;
  nodes:         DeviceNode[];
  edges:         Edge[];
  labName:       string | null;
  simState:      SimState;
  sessionId:     string | null;
  /** Changes whenever new syslog or live state arrives, to refresh port states. */
  refreshKey:    number;
  /** The running lab's live state (hostnames, host addresses, booting). */
  live?:         LiveState | null;
  onSelect:      (s: Selection) => void;
  onOpenConsole: (deviceId: string) => void;
  onEditNode:    (node: DeviceNode) => void;
  onDeleteEdge:  (edgeId: string) => void;
  /** Open the packet capture on this link. */
  onCaptureLink?: (edgeId: string) => void;
  /** Inside another side panel (with tabs): no frame or fixed width of its own. */
  bare?:         boolean;
}

export function InspectorPanel(props: InspectorProps) {
  const { selection, nodes, edges } = props;
  const node = selection.kind === "node" ? nodes.find((n) => n.id === selection.id) : undefined;
  const edge = selection.kind === "edge" ? edges.find((e) => e.id === selection.id) : undefined;

  const body = node ? <NodeView {...props} node={node} />
    : edge ? <EdgeView {...props} edge={edge} />
    : <LabView {...props} />;
  if (props.bare) return <div className="flex flex-col text-fg">{body}</div>;
  return (
    <aside className="flex w-72 shrink-0 flex-col overflow-y-auto border-l border-line bg-white text-fg">
      {body}
    </aside>
  );
}

// ── Live state ───────────────────────────────────────────────────────────────

function useDeviceStates(ids: string[], sessionId: string | null, running: boolean, refreshKey: number) {
  const [states, setStates] = useState<Record<string, DeviceState>>({});
  const key = ids.join(",");
  useEffect(() => {
    if (!running || !sessionId || !key) { setStates({}); return; }
    let cancelled = false;
    Promise.all(key.split(",").map((id) => getDeviceState(sessionId, id).catch(() => null)))
      .then((list) => {
        if (cancelled) return;
        setStates(Object.fromEntries(list.filter(Boolean).map((s) => [s!.id, s!])));
      });
    return () => { cancelled = true; };
  }, [key, sessionId, running, refreshKey]);
  return states;
}

function linkState(state: DeviceState | undefined, port: string | undefined, cabled = true) {
  const iface = port ? state?.interfaces[port] : undefined;
  if (!iface) return null;
  if (iface.admin_state === "DOWN") return { label: "admin down", color: "text-warn" };
  if (iface.oper_state === "UP") return { label: "up", color: "text-ok" };
  // An unplugged port is not a fault (IOS calls it "notconnect").
  return cabled ? { label: "down", color: "text-danger" } : { label: "notconnect", color: "text-fg-subtle" };
}

// ── Views ────────────────────────────────────────────────────────────────────

function Header({ title, subtitle }: { title: string; subtitle?: string }) {
  return (
    <div className="border-b border-line px-4 py-3">
      <h2 className="truncate text-sm font-semibold">{title}</h2>
      {subtitle && <p className="mt-0.5 text-xs text-fg-muted">{subtitle}</p>}
    </div>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="border-b border-overlay px-4 py-3">
      <h3 className="mb-2 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">{title}</h3>
      {children}
    </section>
  );
}

function ActionButton({ onClick, disabled, icon: Icon, children, danger }: {
  onClick: () => void; disabled?: boolean; icon: React.ElementType; children: React.ReactNode; danger?: boolean;
}) {
  return (
    <button onClick={onClick} disabled={disabled}
      className={"flex items-center gap-1.5 rounded-md border px-2.5 py-1 text-xs disabled:cursor-not-allowed disabled:opacity-50 " +
        (danger ? "border-danger/25 text-danger hover:bg-danger/10" : "border-line text-fg hover:bg-surface")}>
      <Icon size={12} aria-hidden="true" /> {children}
    </button>
  );
}

/** A device's name as the running lab knows it (a console "hostname" wins). */
function nameOf(n: DeviceNode | undefined, live?: LiveState | null): string {
  if (!n) return "";
  return String(live?.devices[n.id]?.hostname || n.data.hostname);
}

function LabView({ nodes, edges, labName, simState, live, onSelect }: InspectorProps) {
  const byId = new Map(nodes.map((n) => [n.id, n]));
  return (
    <>
      <Header title={labName ?? "Untitled lab"} subtitle={`${nodes.length} devices · ${edges.length} links · ${simState === "running" ? "Started" : "Stopped"}`} />
      <Section title="Devices">
        {nodes.length === 0 ? (
          <p className="text-xs text-fg-muted">Drag devices from the left panel onto the canvas.</p>
        ) : (
          <ul className="-mx-2">
            {nodes.map((n) => (
              <li key={n.id}>
                <button onClick={() => onSelect({ kind: "node", id: n.id })}
                  className="flex w-full items-center justify-between rounded px-2 py-1 text-left text-xs hover:bg-surface">
                  <span className="font-medium">{nameOf(n, live)}</span>
                  <span className="flex items-center gap-1 text-fg-subtle">{modelName(n)} <ChevronRight size={11} /></span>
                </button>
              </li>
            ))}
          </ul>
        )}
      </Section>
      <Section title="Links">
        {edges.length === 0 ? (
          <p className="text-xs leading-relaxed text-fg-muted">
            To cable two devices, drag from a blue dot on one device to another device,
            then choose the interface at each end.
          </p>
        ) : (
          <ul className="-mx-2">
            {edges.map((e) => (
              <li key={e.id}>
                <button onClick={() => onSelect({ kind: "edge", id: e.id })}
                  className="w-full rounded px-2 py-1 text-left font-mono text-[11px] hover:bg-surface">
                  {nameOf(byId.get(e.source), live)} {portOn(e, e.source)} ↔ {nameOf(byId.get(e.target), live)} {portOn(e, e.target)}
                </button>
              </li>
            ))}
          </ul>
        )}
      </Section>
    </>
  );
}

/** The Internet cloud's ISP addresses unless the lab gives others (devices/cloud.py DEFAULT_PORTS). */
const CLOUD_PORTS = [
  { port: "eth0", address: "203.0.113.1/24" },
  { port: "eth1", address: "198.51.100.1/24" },
  { port: "eth2", address: "192.0.2.1/24" },
];

function NodeView({ node, nodes, edges, simState, sessionId, refreshKey, live, onOpenConsole, onEditNode }: InspectorProps & { node: DeviceNode }) {
  const running = simState === "running";
  const now = running ? live?.devices[node.id] : undefined;
  // The DNS server in use now (changed in the console or given by DHCP), not the saved one.
  const dns = now ? now.dns : node.data.dns;
  // While the lab runs, a host's address as it is now (console or DHCP).
  const ip = now ? now.ip : node.data.ip;
  const gateway = now ? now.gateway : node.data.gateway;
  const states = useDeviceStates([node.id], sessionId, running, refreshKey);
  const used = useMemo(() => usedPorts(node.id, nodes, edges), [node.id, nodes, edges]);
  const ports = cablePorts(node);
  // The Internet cloud: an ISP address on every port, no console.
  const isCloud = node.data.catalogId === "internet-cloud";
  const ispPorts = now?.cloud?.ports ?? node.data.config?.cloud?.ports ?? CLOUD_PORTS;
  // Generic switches and routers have a settings panel; a hub, its status.
  const isGeneric = isGenericDevice(node.data.catalogId);
  const isHub = node.data.catalogId === "generic-hub";
  const showAll = node.data.model !== "host" || isCloud || isHub;
  const listed = showAll ? ports : ports.slice(0, 1);

  return (
    <>
      <Header title={String(now?.hostname || node.data.hostname)}
        subtitle={now?.booting ? `${modelName(node)} · booting` : modelName(node)} />
      <div className="flex gap-2 border-b border-overlay px-4 py-2.5">
        {isCloud
          ? <ActionButton onClick={() => onOpenConsole(node.id)} icon={Globe}>ISP and hosts</ActionButton>
          : isHub
          ? <ActionButton onClick={() => onOpenConsole(node.id)} icon={Activity}>Status</ActionButton>
          : isGeneric
          ? <ActionButton onClick={() => onOpenConsole(node.id)} icon={Settings2}>Settings</ActionButton>
          : <ActionButton onClick={() => onOpenConsole(node.id)} icon={Terminal}>Console</ActionButton>}
        <ActionButton onClick={() => onEditNode(node)} icon={Pencil}>Edit</ActionButton>
      </div>
      {isCloud && (
        <Section title="ISP addresses">
          {ispPorts.map((p) => (
            <p key={p.port} className="font-mono text-xs">
              <span className="text-fg-muted">{p.port}</span> {p.address || "off"}
            </p>
          ))}
        </Section>
      )}
      {ip && !isCloud && (
        <Section title={now?.autoconfigured ? "Addressing · automatic" : now?.dhcp ? "Addressing · from DHCP" : "Addressing"}>
          <p className="font-mono text-xs">{ip}</p>
          {now?.autoconfigured && (
            <p className="mt-0.5 text-xs text-fg-muted">
              No DHCP server answered, so it gave itself this address. It only reaches devices with a
              169.254 address on the same network, and keeps asking for a real one.
            </p>
          )}
          {gateway && <p className="mt-0.5 font-mono text-xs text-fg-muted">gateway {gateway}</p>}
          {dns && <p className="mt-0.5 font-mono text-xs text-fg-muted">DNS {dns}</p>}
        </Section>
      )}
      {node.data.model === "host" && !isCloud && (now?.ipv6 || (!running && node.data.config?.ipv6)) && (
        <Section title={(now?.ipv6 ?? node.data.config?.ipv6)?.auto ? "IPv6 · automatic (SLAAC)" : "IPv6"}>
          {running && now?.ipv6?.current ? (
            <>
              {now.ipv6.current.addresses.map((a) => <p key={a} className="font-mono text-xs">{a}</p>)}
              {!now.ipv6.current.addresses.length && (
                <p className="text-xs text-fg-muted">No address yet: waiting for a router advertisement.</p>
              )}
              <p className="mt-0.5 font-mono text-xs text-fg-muted">link-local {now.ipv6.current.link_local}</p>
              {now.ipv6.current.gateway && (
                <p className="mt-0.5 font-mono text-xs text-fg-muted">gateway {now.ipv6.current.gateway}</p>
              )}
              {now.ipv6.dns && <p className="mt-0.5 font-mono text-xs text-fg-muted">DNS {now.ipv6.dns}</p>}
            </>
          ) : node.data.config?.ipv6?.auto ? (
            <p className="text-xs text-fg-muted">Builds its address from router advertisements at Start.</p>
          ) : (
            <>
              {node.data.config?.ipv6?.address && <p className="font-mono text-xs">{node.data.config.ipv6.address}</p>}
              {node.data.config?.ipv6?.gateway && (
                <p className="mt-0.5 font-mono text-xs text-fg-muted">gateway {node.data.config.ipv6.gateway}</p>
              )}
              {node.data.config?.ipv6?.dns && (
                <p className="mt-0.5 font-mono text-xs text-fg-muted">DNS {node.data.config.ipv6.dns}</p>
              )}
            </>
          )}
        </Section>
      )}
      {isGeneric && !isHub && (
        <Section title="Settings">
          <p className="text-xs text-fg-muted">
            {node.data.config?.generic
              ? "Set from its panel, loaded at every Start. Wipe goes back to factory settings."
              : running
                ? "Open Settings to change them. Stop or Save keeps what you apply with the lab."
                : "Factory settings. Start the lab, then open Settings."}
          </p>
        </Section>
      )}
      {node.data.model !== "host" && !isGeneric && (
        <Section title="Saved configuration">
          <p className="text-xs text-fg-muted">
            {savedConfigLines(node.data) > 0
              ? `${savedConfigLines(node.data)} lines from "write memory", loaded at every Start. Wipe erases them.`
              : running
                ? "Nothing kept yet: \"write memory\" in the console, then Stop or Save."
                : "None: the device starts with factory settings."}
          </p>
        </Section>
      )}
      <Section title={`Interfaces · ${used.size} of ${ports.length} connected`}>
        <table className="w-full text-xs">
          <tbody>
            {listed.map((port) => {
              const peer = used.get(port);
              const st = linkState(states[node.id], port, !!peer);
              return (
                <tr key={port} className="border-b border-surface last:border-0">
                  <td className="py-1 pr-2 font-mono">{port}</td>
                  <td className="truncate py-1 pr-2 text-fg-muted">{peer ?? <span className="text-line">—</span>}</td>
                  <td className="py-1 text-right">
                    {running && st ? <span className={"font-medium " + st.color}>{st.label}</span>
                      : <span className="text-fg-subtle">{peer ? "cabled" : ""}</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </Section>
    </>
  );
}

function EdgeView({ edge, nodes, simState, sessionId, refreshKey, live, onDeleteEdge, onCaptureLink, onSelect }: InspectorProps & { edge: Edge }) {
  const running = simState === "running";
  const liveLink = running ? live?.links[edge.id] : undefined;
  const a = nodes.find((n) => n.id === edge.source);
  const b = nodes.find((n) => n.id === edge.target);
  const states = useDeviceStates([edge.source, edge.target], sessionId, running, refreshKey);
  const ends = [
    { node: a, port: portOn(edge, edge.source) },
    { node: b, port: portOn(edge, edge.target) },
  ];
  return (
    <>
      <Header title="Link" subtitle={`${nameOf(a, live)} ↔ ${nameOf(b, live)}`} />
      <Section title="Endpoints">
        {ends.map(({ node, port }, i) => {
          // The live link state also knows spanning tree (blocking ends).
          const end = liveLink ? (i === 0 ? liveLink.a : liveLink.b) : undefined;
          const st = end
            ? { label: LINK_STYLE[end].label, color: "", style: { color: LINK_STYLE[end].color } }
            : node ? linkState(states[node.id], port) : null;
          return (
            <button key={i} onClick={() => node && onSelect({ kind: "node", id: node.id })}
              className="-mx-2 flex w-[calc(100%+16px)] items-center justify-between rounded px-2 py-1.5 text-left text-xs hover:bg-surface">
              <span><span className="font-medium">{nameOf(node, live)}</span> <span className="font-mono text-fg-muted">{port}</span></span>
              {running && st ? <span className={st.color} style={"style" in st ? st.style : undefined}>{st.label}</span> : null}
            </button>
          );
        })}
      </Section>
      <div className="flex flex-wrap gap-2 px-4 py-3">
        {onCaptureLink && (
          <ActionButton onClick={() => onCaptureLink(edge.id)} icon={Activity}>Capture on this link</ActionButton>
        )}
        <ActionButton onClick={() => onDeleteEdge(edge.id)} icon={Trash2} danger>Unplug</ActionButton>
      </div>
      {!running && (
        <p className="flex items-start gap-1.5 px-4 text-xs text-fg-muted">
          <Cable size={12} className="mt-0.5 shrink-0" aria-hidden="true" />
          Start the lab to see whether this link is up.
        </p>
      )}
    </>
  );
}

function modelName(n: DeviceNode) {
  return DEFAULT_DEVICE_CATALOG.find((e) => e.id === n.data.catalogId)?.modelName ?? n.data.model;
}
