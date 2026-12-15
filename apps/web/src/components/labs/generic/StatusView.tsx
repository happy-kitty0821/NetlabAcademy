"use client";

/**
 * What a generic switch, router or the hub sees right now: ports, link
 * aggregation, spanning tree, MAC addresses, LLDP neighbours, routes, ARP,
 * DHCP leases, NAT translations and OSPF neighbours.
 */

import type {
  GenericLldpRow, GenericRouteRow, GenericRouterStatus, GenericSwitchStatus, HubStatus,
} from "@/lib/simulation-api";
import { Section, StateText, TD, Table } from "./ui";

const ROLE: Record<string, string> = {
  root: "root", designated: "designated", alternate: "alternate (blocked)", backup: "backup (blocked)",
  disabled: "—",
};

function Lldp({ rows, enabled }: { rows: GenericLldpRow[]; enabled: boolean }) {
  return (
    <Section title="LLDP neighbours">
      <Table head={["Port", "Neighbour", "Its port", "Address", "Kind"]}
        empty={enabled ? "None heard yet: LLDP speaks every 30 s of lab time." : "LLDP is off."}>
        {rows.map((r) => (
          <tr key={r.port + r.system}>
            <td className={TD + " font-mono"}>{r.port}</td>
            <td className={TD} title={r.description}>{r.system}</td>
            <td className={TD + " font-mono"}>{r.remote_port}</td>
            <td className={TD + " font-mono"}>{r.address || "—"}</td>
            <td className={TD}>{r.capabilities.includes("R") ? "router" : r.capabilities.includes("B") ? "switch" : r.capabilities || "—"}</td>
          </tr>
        ))}
      </Table>
    </Section>
  );
}

function Routes({ rows }: { rows: GenericRouteRow[] }) {
  return (
    <Section title="Routing table">
      <Table head={["Network", "Via", "Port", "Learned from"]} empty="No routes.">
        {rows.map((r) => (
          <tr key={r.network + r.next_hop + r.interface}>
            <td className={TD + " font-mono"}>{r.network}</td>
            <td className={TD + " font-mono"}>{r.next_hop || "directly connected"}</td>
            <td className={TD + " font-mono"}>{r.interface}</td>
            <td className={TD}>{r.source}</td>
          </tr>
        ))}
      </Table>
    </Section>
  );
}

export function SwitchStatusView({ status, lldp }: { status: GenericSwitchStatus; lldp: boolean }) {
  return (
    <div className="grid gap-5 xl:grid-cols-2">
      <Section title="Ports">
        <Table head={["Port", "State", "VLAN", "Spanning tree", "Connected to"]}>
          {status.ports.map((p) => (
            <tr key={p.name}>
              <td className={TD + " font-mono"}>{p.name}</td>
              <td className={TD} title={p.error || undefined}><StateText state={p.state} />{p.error && <span className="text-fg-subtle"> ({p.error})</span>}</td>
              <td className={TD}>{p.lag !== null ? `group ${p.lag}` : p.mode === "trunk" ? `trunk, native ${p.vlan}` : p.vlan}</td>
              <td className={TD}>{p.state === "up" && p.stp_role ? `${ROLE[p.stp_role] ?? p.stp_role}, ${p.stp_state}` : "—"}</td>
              <td className={TD + " text-fg-muted"}>{p.connected || "—"}</td>
            </tr>
          ))}
        </Table>
      </Section>
      <div className="space-y-5">
        <Section title="Link aggregation">
          <Table head={["Group", "State", "Protocol", "Members"]} empty="No groups.">
            {status.lags.map((g) => (
              <tr key={g.id}>
                <td className={TD}>{g.id}</td>
                <td className={TD}><StateText state={g.up ? "up" : "down"} /></td>
                <td className={TD}>{g.protocol === "on" ? "static" : `LACP ${g.protocol}`}</td>
                <td className={TD + " font-mono"}>
                  {g.members.map((m) => (
                    <span key={m.name} className="mr-2" title={m.state === "P" ? "bundled" : m.state === "s" ? "suspended" : m.state === "I" ? "stand-alone" : "down"}>
                      {m.name}<span className={m.state === "P" ? "text-ok" : "text-warn"}>({m.state})</span>
                    </span>
                  ))}
                </td>
              </tr>
            ))}
          </Table>
          {status.lags.length > 0 && <p className="mt-1 text-[11px] text-fg-subtle">P bundled · I stand-alone · s suspended · D down</p>}
        </Section>
        <Section title="Spanning tree">
          <Table head={["VLAN", "Root bridge", "This switch", "Root port", "Cost"]} empty="Spanning tree is off.">
            {status.stp.map((t) => (
              <tr key={t.vlan}>
                <td className={TD}>{t.vlan}</td>
                <td className={TD + " font-mono"}>{t.is_root ? <span className="font-sans font-semibold text-ok">this switch</span> : t.root}</td>
                <td className={TD + " font-mono"}>{t.bridge}</td>
                <td className={TD + " font-mono"}>{t.root_port || "—"}</td>
                <td className={TD}>{t.cost}</td>
              </tr>
            ))}
          </Table>
        </Section>
        <Lldp rows={status.lldp} enabled={lldp} />
        <Section title={`MAC address table · ${status.macs.length}`}>
          <Table head={["MAC address", "VLAN", "Port"]} empty="Empty: the switch learns addresses from the frames it receives.">
            {status.macs.map((m) => (
              <tr key={m.mac + m.vlan}>
                <td className={TD + " font-mono"}>{m.mac}</td>
                <td className={TD}>{m.vlan}</td>
                <td className={TD + " font-mono"}>{m.port}</td>
              </tr>
            ))}
          </Table>
        </Section>
        {status.routes.length > 0 && <Routes rows={status.routes} />}
      </div>
    </div>
  );
}

export function RouterStatusView({ status, lldp }: { status: GenericRouterStatus; lldp: boolean }) {
  return (
    <div className="grid gap-5 xl:grid-cols-2">
      <div className="space-y-5">
        <Section title="Interfaces">
          <Table head={["Port", "State", "Address", "Connected to"]}>
            {status.interfaces.map((i) => (
              <tr key={i.name}>
                <td className={TD + " font-mono"}>{i.name}</td>
                <td className={TD}><StateText state={i.state} /></td>
                <td className={TD + " font-mono"}>{i.address || "—"}{i.method === "dhcp" && <span className="font-sans text-fg-subtle"> (DHCP)</span>}</td>
                <td className={TD + " text-fg-muted"}>{i.connected || "—"}</td>
              </tr>
            ))}
          </Table>
        </Section>
        <Routes rows={status.routes} />
        <Section title="OSPF neighbours">
          <Table head={["Router ID", "Address", "Port", "Area", "State"]} empty="None.">
            {status.ospf.map((n) => (
              <tr key={n.router_id + n.interface}>
                <td className={TD + " font-mono"}>{n.router_id}</td>
                <td className={TD + " font-mono"}>{n.address}</td>
                <td className={TD + " font-mono"}>{n.interface}</td>
                <td className={TD}>{n.area}</td>
                <td className={TD}><span className={n.state.toLowerCase().startsWith("full") ? "text-ok" : "text-warn"}>{n.state}</span></td>
              </tr>
            ))}
          </Table>
        </Section>
      </div>
      <div className="space-y-5">
        <Section title="ARP table">
          <Table head={["Address", "MAC address"]} empty="Empty.">
            {status.arp.map((a) => (
              <tr key={a.address}><td className={TD + " font-mono"}>{a.address}</td><td className={TD + " font-mono"}>{a.mac}</td></tr>
            ))}
          </Table>
        </Section>
        <Section title="DHCP leases">
          <Table head={["Address", "MAC address", "Pool"]} empty="None given out.">
            {status.leases.map((l) => (
              <tr key={l.address}>
                <td className={TD + " font-mono"}>{l.address}</td><td className={TD + " font-mono"}>{l.mac}</td>
                <td className={TD + " font-mono"}>{l.pool}</td>
              </tr>
            ))}
          </Table>
        </Section>
        <Section title="NAT translations">
          <Table head={["Protocol", "Inside", "Outside", "Remote", ""]} empty="None.">
            {status.nat.map((t, i) => (
              <tr key={i}>
                <td className={TD}>{t.protocol || "—"}</td>
                <td className={TD + " font-mono"}>{t.inside}</td>
                <td className={TD + " font-mono"}>{t.outside}</td>
                <td className={TD + " font-mono"}>{t.remote || "—"}</td>
                <td className={TD + " text-fg-subtle"}>{t.static ? "forward" : ""}</td>
              </tr>
            ))}
          </Table>
        </Section>
        <Lldp rows={status.lldp} enabled={lldp} />
      </div>
    </div>
  );
}

export function HubStatusView({ status }: { status: HubStatus }) {
  const storm = status.storm ?? [];
  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
      {storm.length > 0 && (
        <p role="status" className="rounded border border-danger px-3 py-2 text-danger lg:col-span-2">
          Broadcast storm: {storm.join(", ")} are cabled in a loop, so every frame circles and multiplies and the
          segment carries nothing else ({status.storm_drops} frames lost). Remove a cable from the loop to end it.
        </p>
      )}
      <Section title={`Ports · ${status.repeated} frames repeated`}>
        <Table head={["Port", "State", "Connected to", "Frames in", "Frames out"]}>
          {status.ports.map((p) => (
            <tr key={p.name}>
              <td className={TD + " font-mono"}>{p.name}</td>
              <td className={TD}><StateText state={p.state} /></td>
              <td className={TD + " text-fg-muted"}>{p.connected || "—"}</td>
              <td className={TD + " tabular-nums"}>{p.rx}</td>
              <td className={TD + " tabular-nums"}>{p.tx}</td>
            </tr>
          ))}
        </Table>
      </Section>
      <Section title="How a hub works">
        <div className="max-w-md space-y-2 leading-relaxed text-fg-muted">
          <p>A hub repeats every frame that comes in on a port out of every other port. It learns no
            addresses, so every device on it sees all the traffic: open the packet trace and ping between two
            PCs to watch a third one receive it too.</p>
          <p>A switch learns where each address is and sends a frame only towards it, which is why switches
            replaced hubs.</p>
          <p className="text-warn">Spanning tree here doesn&apos;t see through a hub: cabling a hub to two ports of
            the same switched network makes a loop that nothing blocks, and traffic across it stops.</p>
          <p className="text-warn">Hubs cabled in a ring, or two hubs joined by two cables, are a broadcast storm:
            nothing gets through until a cable in the loop is removed.</p>
        </div>
      </Section>
    </div>
  );
}
