"use client";

/**
 * The generic switch's settings, one tab at a time: ports, VLANs, link
 * aggregation, spanning tree and LLDP, mirroring and port security, and
 * its addresses and routing.  It edits a draft; the panel applies it.
 */

import type { GenericLag, GenericSwitchPort, GenericSwitchSettings } from "@/lib/simulation-api";
import {
  AddButton, Check, INPUT, PortChips, RemoveButton, SELECT, Section, TD, Table, num,
} from "./ui";

export type SwitchTab = "ports" | "vlans" | "lags" | "stp" | "mirror" | "ip";

export const SWITCH_TABS: { id: SwitchTab; label: string }[] = [
  { id: "ports", label: "Ports" },
  { id: "vlans", label: "VLANs" },
  { id: "lags", label: "Link aggregation" },
  { id: "stp", label: "Spanning tree & LLDP" },
  { id: "mirror", label: "Mirroring & security" },
  { id: "ip", label: "IP & routing" },
];

const PRIORITIES = Array.from({ length: 16 }, (_, i) => i * 4096);

type Props = {
  tab: SwitchTab;
  draft: GenericSwitchSettings;
  edit: (next: GenericSwitchSettings) => void;
};

export function SwitchSettings({ tab, draft, edit }: Props) {
  const lagOf = new Map(draft.lags.flatMap((g) => g.members.map((m) => [m, g.id] as const)));
  const vlanIds = [1, ...draft.vlans.map((v) => v.id)];
  const setPort = (name: string, patch: Partial<GenericSwitchPort>) =>
    edit({ ...draft, ports: draft.ports.map((p) => (p.name === name ? { ...p, ...patch } : p)) });
  const setLag = (id: number, patch: Partial<GenericLag>) =>
    edit({ ...draft, lags: draft.lags.map((g) => (g.id === id ? { ...g, ...patch } : g)) });

  const vlanSelect = (value: number, onChange: (v: number) => void, label: string, disabled = false) => (
    <select aria-label={label} className={SELECT} value={value} disabled={disabled}
      onChange={(e) => onChange(Number(e.target.value))}>
      {vlanIds.map((v) => (
        <option key={v} value={v}>{v}{draft.vlans.find((x) => x.id === v)?.name ? ` ${draft.vlans.find((x) => x.id === v)!.name}` : v === 1 ? " default" : ""}</option>
      ))}
    </select>
  );

  if (tab === "ports") {
    return (
      <Section title="Ports"
        hint={<>An <b>access</b> port carries one VLAN untagged; a <b>trunk</b> carries several, tagged (802.1Q), with
          one untagged (native) VLAN. <b>Edge</b> ports face computers: they forward at once instead of waiting for spanning tree.
          Ports in a link aggregation group take their VLANs from the group.</>}>
        <Table head={["Port", "On", "Description", "Mode", "VLAN", "Trunk VLANs", "Edge", "STP cost"]}>
          {draft.ports.map((p) => {
            const lag = lagOf.get(p.name);
            const trunk = p.mode === "trunk";
            return (
              <tr key={p.name}>
                <td className={TD + " font-mono"}>{p.name}</td>
                <td className={TD}><Check label={`${p.name} enabled`} checked={p.enabled}
                  onChange={(v) => setPort(p.name, { enabled: v })} /></td>
                <td className={TD}><input aria-label={`${p.name} description`} className={INPUT + " w-36 font-sans"}
                  value={p.description} maxLength={80} placeholder="—"
                  onChange={(e) => setPort(p.name, { description: e.target.value })} /></td>
                {lag !== undefined ? (
                  <td className={TD + " text-fg-muted"} colSpan={4}>In link aggregation group {lag}</td>
                ) : (
                  <>
                    <td className={TD}>
                      <select aria-label={`${p.name} mode`} className={SELECT} value={p.mode}
                        onChange={(e) => setPort(p.name, e.target.value === "trunk"
                          ? { mode: "trunk", edge: false, security: null } : { mode: "access" })}>
                        <option value="access">access</option>
                        <option value="trunk">trunk</option>
                      </select>
                    </td>
                    <td className={TD}>
                      {trunk
                        ? <span className="inline-flex items-center gap-1 text-fg-muted">native
                            {vlanSelect(p.native, (v) => setPort(p.name, { native: v }), `${p.name} native VLAN`)}</span>
                        : vlanSelect(p.vlan, (v) => setPort(p.name, { vlan: v }), `${p.name} VLAN`)}
                    </td>
                    <td className={TD}>
                      {trunk && <input aria-label={`${p.name} allowed VLANs`} className={INPUT + " w-28"}
                        value={p.allowed} placeholder="all" onChange={(e) => setPort(p.name, { allowed: e.target.value })} />}
                    </td>
                    <td className={TD}>
                      <Check label={`${p.name} edge port`} checked={p.edge} disabled={trunk}
                        onChange={(v) => setPort(p.name, { edge: v })} />
                    </td>
                  </>
                )}
                <td className={TD}>
                  <input aria-label={`${p.name} spanning tree cost`} className={INPUT + " w-20"} inputMode="numeric"
                    value={p.cost ?? ""} placeholder="auto"
                    onChange={(e) => setPort(p.name, { cost: e.target.value.trim() ? num(e.target.value) : null })} />
                </td>
              </tr>
            );
          })}
        </Table>
      </Section>
    );
  }

  if (tab === "vlans") {
    const usedBy = (id: number) => [
      ...draft.ports.filter((p) => !lagOf.has(p.name) && (p.mode === "access" ? p.vlan === id : p.native === id)).map((p) => p.name),
      ...draft.lags.filter((g) => (g.port_mode === "access" ? g.vlan === id : g.native === id)).map((g) => `group ${g.id}`),
      ...draft.interfaces.filter((s) => s.vlan === id).map(() => "a VLAN interface"),
    ];
    const next = () => {
      let id = 10;
      while (vlanIds.includes(id)) id += 10;
      return id <= 4094 ? id : 2;
    };
    return (
      <Section title="VLANs" hint="VLAN 1 is the default VLAN: every port starts in it and it can't be removed.">
        <Table head={["ID", "Name", ""]}>
          <tr><td className={TD + " font-mono"}>1</td><td className={TD + " text-fg-muted"}>default</td><td /></tr>
          {draft.vlans.map((v, i) => {
            const used = usedBy(v.id);
            return (
              <tr key={i}>
                <td className={TD}><input aria-label={`VLAN ${i + 1} ID`} className={INPUT + " w-20"} inputMode="numeric"
                  value={Number.isNaN(v.id) ? "" : v.id}
                  onChange={(e) => edit({ ...draft, vlans: draft.vlans.map((x, k) => (k === i ? { ...x, id: num(e.target.value) } : x)) })} /></td>
                <td className={TD}><input aria-label={`VLAN ${v.id} name`} className={INPUT + " w-40 font-sans"} maxLength={32}
                  value={v.name} placeholder="optional"
                  onChange={(e) => edit({ ...draft, vlans: draft.vlans.map((x, k) => (k === i ? { ...x, name: e.target.value } : x)) })} /></td>
                <td className={TD}><RemoveButton label={`Remove VLAN ${v.id}`} disabled={used.length > 0}
                  title={used.length ? `In use: ${used.join(", ")}` : undefined}
                  onClick={() => edit({ ...draft, vlans: draft.vlans.filter((_, k) => k !== i) })} /></td>
              </tr>
            );
          })}
        </Table>
        <AddButton disabled={draft.vlans.length >= 64}
          onClick={() => edit({ ...draft, vlans: [...draft.vlans, { id: next(), name: "" }] })}>Add VLAN</AddButton>
      </Section>
    );
  }

  if (tab === "lags") {
    const ports = draft.ports.map((p) => p.name);
    const nextId = () => { let id = 1; while (draft.lags.some((g) => g.id === id)) id++; return id; };
    return (
      <Section title="Link aggregation (802.1AX)"
        hint={<>Bundle several cables between two switches into one logical link. <b>LACP active</b> starts the
          negotiation, <b>passive</b> answers it (one end must be active); <b>static</b> bundles without LACP, and both
          ends must be static. The members must match at both ends.</>}>
        <div className="space-y-3">
          {draft.lags.map((g) => (
            <div key={g.id} className="rounded-lg border border-line p-2.5">
              <div className="mb-2 flex flex-wrap items-center gap-2">
                <span className="font-semibold">Group {g.id}</span>
                <select aria-label={`Group ${g.id} mode`} className={SELECT} value={g.mode}
                  onChange={(e) => setLag(g.id, { mode: e.target.value as GenericLag["mode"] })}>
                  <option value="lacp-active">LACP active</option>
                  <option value="lacp-passive">LACP passive</option>
                  <option value="static">Static</option>
                </select>
                <select aria-label={`Group ${g.id} port mode`} className={SELECT} value={g.port_mode}
                  onChange={(e) => setLag(g.id, { port_mode: e.target.value as "access" | "trunk" })}>
                  <option value="access">access</option>
                  <option value="trunk">trunk</option>
                </select>
                {g.port_mode === "trunk" ? (
                  <>
                    <span className="inline-flex items-center gap-1 text-fg-muted">native
                      {vlanSelect(g.native, (v) => setLag(g.id, { native: v }), `Group ${g.id} native VLAN`)}</span>
                    <input aria-label={`Group ${g.id} allowed VLANs`} className={INPUT + " w-28"} value={g.allowed}
                      placeholder="all VLANs" onChange={(e) => setLag(g.id, { allowed: e.target.value })} />
                  </>
                ) : (
                  <span className="inline-flex items-center gap-1 text-fg-muted">VLAN
                    {vlanSelect(g.vlan, (v) => setLag(g.id, { vlan: v }), `Group ${g.id} VLAN`)}</span>
                )}
                <span className="ml-auto">
                  <RemoveButton label={`Remove group ${g.id}`}
                    onClick={() => edit({ ...draft, lags: draft.lags.filter((x) => x.id !== g.id) })} />
                </span>
              </div>
              <PortChips label={`Group ${g.id} members`} ports={ports} selected={g.members}
                onChange={(members) => setLag(g.id, { members })}
                disabled={(p) => {
                  const other = lagOf.get(p);
                  if (other !== undefined && other !== g.id) return `In group ${other}`;
                  if (draft.mirror?.destination === p) return "The mirroring destination";
                  return g.members.length >= 8 ? "At most 8 ports" : false;
                }} />
            </div>
          ))}
        </div>
        <AddButton disabled={draft.lags.length >= 8}
          onClick={() => edit({ ...draft, lags: [...draft.lags, { id: nextId(), mode: "lacp-active", members: [],
            port_mode: "trunk", vlan: 1, allowed: "", native: 1 }] })}>Add group</AddButton>
      </Section>
    );
  }

  if (tab === "stp") {
    return (
      <div className="grid gap-5 md:grid-cols-2">
        <Section title="Rapid spanning tree (802.1w)"
          hint="Spanning tree blocks redundant links so frames can't loop, and opens one again when a link fails. The switch with the lowest bridge priority becomes the root; each VLAN has its own tree.">
          <div className="space-y-2">
            <Check label="Spanning tree on" checked={draft.stp.enabled}
              onChange={(v) => edit({ ...draft, stp: { ...draft.stp, enabled: v } })}>Spanning tree on</Check>
            <label className="flex items-center gap-2">
              <span className="text-fg-muted">Bridge priority</span>
              <select className={SELECT} value={draft.stp.priority} disabled={!draft.stp.enabled}
                onChange={(e) => edit({ ...draft, stp: { ...draft.stp, priority: Number(e.target.value) } })}>
                {PRIORITIES.map((p) => <option key={p} value={p}>{p}{p === 32768 ? " (default)" : p === 0 ? " (always root)" : ""}</option>)}
              </select>
            </label>
            {!draft.stp.enabled && (
              <p className="text-warn">With spanning tree off, a loop in the cabling floods the network.</p>
            )}
          </div>
        </Section>
        <Section title="LLDP (802.1AB)"
          hint="Link Layer Discovery Protocol: the switch tells its neighbours its name, port and address, and lists theirs on the Status tab.">
          <Check label="LLDP on" checked={draft.lldp} onChange={(v) => edit({ ...draft, lldp: v })}>LLDP on</Check>
        </Section>
      </div>
    );
  }

  if (tab === "mirror") {
    const ports = draft.ports.map((p) => p.name);
    const m = draft.mirror;
    const access = draft.ports.filter((p) => p.mode === "access" && !lagOf.has(p.name));
    return (
      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Port mirroring"
          hint="Copies the frames of some ports out of another, for a packet analyzer. The destination port only sends the copies.">
          <Check label="Mirroring on" checked={m !== null}
            onChange={(v) => edit({ ...draft, mirror: v
              ? { sources: [], direction: "both", destination: ports.find((p) => !lagOf.has(p)) ?? ports[0] } : null })}>
            Mirroring on</Check>
          {m && (
            <div className="mt-2 space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-fg-muted">Copy</span>
                <select aria-label="Direction" className={SELECT} value={m.direction}
                  onChange={(e) => edit({ ...draft, mirror: { ...m, direction: e.target.value as "both" | "rx" | "tx" } })}>
                  <option value="both">received and sent</option>
                  <option value="rx">received</option>
                  <option value="tx">sent</option>
                </select>
                <span className="text-fg-muted">frames to</span>
                <select aria-label="Destination port" className={SELECT + " font-mono"} value={m.destination}
                  onChange={(e) => edit({ ...draft, mirror: { ...m, destination: e.target.value,
                    sources: m.sources.filter((s) => s !== e.target.value) } })}>
                  {ports.filter((p) => !lagOf.has(p)).map((p) => <option key={p} value={p}>{p}</option>)}
                </select>
              </div>
              <p className="text-fg-muted">From these ports:</p>
              <PortChips label="Mirrored ports" ports={ports} selected={m.sources}
                onChange={(sources) => edit({ ...draft, mirror: { ...m, sources } })}
                disabled={(p) => (p === m.destination ? "The destination" : false)} />
            </div>
          )}
        </Section>
        <Section title="Port security"
          hint="Limits how many devices (MAC addresses) an access port accepts. Sticky keeps the ones it learned. On a violation the port shuts down (err-disabled), or drops the frames and counts them (restrict), or just drops them (protect).">
          <Table head={["Port", "On", "Max", "Violation", "Sticky"]} empty="No access ports outside link aggregation groups.">
            {access.map((p) => {
              const s = p.security;
              return (
                <tr key={p.name}>
                  <td className={TD + " font-mono"}>{p.name}</td>
                  <td className={TD}><Check label={`Port security on ${p.name}`} checked={s !== null}
                    onChange={(v) => setPort(p.name, { security: v ? { max: 1, violation: "shutdown", sticky: false } : null })} /></td>
                  <td className={TD}><input aria-label={`${p.name} maximum addresses`} className={INPUT + " w-14"} inputMode="numeric"
                    disabled={!s} value={s ? (Number.isNaN(s.max) ? "" : s.max) : ""}
                    onChange={(e) => s && setPort(p.name, { security: { ...s, max: num(e.target.value) } })} /></td>
                  <td className={TD}>
                    <select aria-label={`${p.name} violation action`} className={SELECT} disabled={!s} value={s?.violation ?? "shutdown"}
                      onChange={(e) => s && setPort(p.name, { security: { ...s, violation: e.target.value as "shutdown" | "restrict" | "protect" } })}>
                      <option value="shutdown">shutdown</option>
                      <option value="restrict">restrict</option>
                      <option value="protect">protect</option>
                    </select>
                  </td>
                  <td className={TD}><Check label={`${p.name} sticky addresses`} checked={Boolean(s?.sticky)} disabled={!s}
                    onChange={(v) => s && setPort(p.name, { security: { ...s, sticky: v } })} /></td>
                </tr>
              );
            })}
          </Table>
        </Section>
      </div>
    );
  }

  // IP & routing
  const svis = draft.interfaces;
  const free = vlanIds.find((v) => !svis.some((s) => s.vlan === v));
  return (
    <div className="grid gap-5 lg:grid-cols-2">
      <Section title={draft.routing ? "VLAN interfaces" : "Management address"}
        hint={draft.routing
          ? "Each VLAN interface is the default gateway of its VLAN: the switch routes between them."
          : "An address in one VLAN to reach the switch itself (ping, LLDP). Turn routing on to route between VLANs."}>
        <Check label="Route between VLANs" checked={draft.routing}
          onChange={(v) => edit({ ...draft, routing: v, interfaces: v ? svis : svis.slice(0, 1), gateway: v ? "" : draft.gateway,
            routes: v ? draft.routes : [] })}>Route between VLANs (Layer 3)</Check>
        <div className="mt-2">
          <Table head={["VLAN", "Address", ""]}>
            {svis.map((s, i) => (
              <tr key={i}>
                <td className={TD}>{vlanSelect(s.vlan, (v) => edit({ ...draft, interfaces: svis.map((x, k) => (k === i ? { ...x, vlan: v } : x)) }), `Interface ${i + 1} VLAN`)}</td>
                <td className={TD}><input aria-label={`VLAN ${s.vlan} address`} className={INPUT + " w-40"} value={s.address}
                  placeholder="10.0.0.2/24"
                  onChange={(e) => edit({ ...draft, interfaces: svis.map((x, k) => (k === i ? { ...x, address: e.target.value } : x)) })} /></td>
                <td className={TD}><RemoveButton label={`Remove the VLAN ${s.vlan} address`}
                  onClick={() => edit({ ...draft, interfaces: svis.filter((_, k) => k !== i) })} /></td>
              </tr>
            ))}
          </Table>
          <AddButton disabled={free === undefined || (!draft.routing && svis.length >= 1)}
            onClick={() => free !== undefined && edit({ ...draft, interfaces: [...svis, { vlan: free, address: "" }] })}>
            Add address</AddButton>
        </div>
        {!draft.routing && (
          <label className="mt-3 flex max-w-xs items-center gap-2">
            <span className="shrink-0 text-fg-muted">Default gateway</span>
            <input className={INPUT} value={draft.gateway} placeholder="10.0.0.1"
              onChange={(e) => edit({ ...draft, gateway: e.target.value })} />
          </label>
        )}
      </Section>
      {draft.routing && (
        <Section title="Static routes" hint="0.0.0.0/0 is the default route: where everything else goes.">
          <RouteTable routes={draft.routes} onChange={(routes) => edit({ ...draft, routes })} />
        </Section>
      )}
    </div>
  );
}

export function RouteTable({ routes, onChange }: {
  routes: { prefix: string; next_hop: string }[];
  onChange: (next: { prefix: string; next_hop: string }[]) => void;
}) {
  return (
    <>
      <Table head={["Network", "Next hop", ""]}>
        {routes.map((r, i) => (
          <tr key={i}>
            <td className={TD}><input aria-label={`Route ${i + 1} network`} className={INPUT + " w-40"} value={r.prefix}
              placeholder="0.0.0.0/0" onChange={(e) => onChange(routes.map((x, k) => (k === i ? { ...x, prefix: e.target.value } : x)))} /></td>
            <td className={TD}><input aria-label={`Route ${i + 1} next hop`} className={INPUT + " w-36"} value={r.next_hop}
              placeholder="10.0.0.1" onChange={(e) => onChange(routes.map((x, k) => (k === i ? { ...x, next_hop: e.target.value } : x)))} /></td>
            <td className={TD}><RemoveButton label={`Remove route ${r.prefix || i + 1}`}
              onClick={() => onChange(routes.filter((_, k) => k !== i))} /></td>
          </tr>
        ))}
      </Table>
      <AddButton disabled={routes.length >= 64}
        onClick={() => onChange([...routes, { prefix: routes.length ? "" : "0.0.0.0/0", next_hop: "" }])}>Add route</AddButton>
    </>
  );
}
