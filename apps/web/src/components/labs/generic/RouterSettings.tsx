"use client";

/**
 * The generic router's settings, one tab at a time: interfaces, static
 * routes, DHCP server, NAT and port forwarding, OSPF and firewall rules.
 * It edits a draft; the panel applies it.
 */

import { useState } from "react";
import { ArrowDown, ArrowUp } from "lucide-react";
import type { GenericFirewallRule, GenericRouterInterface, GenericRouterSettings } from "@/lib/simulation-api";
import { RouteTable } from "./SwitchSettings";
import {
  AddButton, Check, INPUT, RemoveButton, SELECT, Section, TD, Table, num,
} from "./ui";

export type RouterTab = "interfaces" | "routes" | "dhcp" | "nat" | "ospf" | "firewall";

export const ROUTER_TABS: { id: RouterTab; label: string }[] = [
  { id: "interfaces", label: "Interfaces" },
  { id: "routes", label: "Static routes" },
  { id: "dhcp", label: "DHCP server" },
  { id: "nat", label: "NAT" },
  { id: "ospf", label: "OSPF" },
  { id: "firewall", label: "Firewall" },
];

type Props = {
  tab: RouterTab;
  draft: GenericRouterSettings;
  edit: (next: GenericRouterSettings) => void;
};

/** The first and last host address of a static interface's subnet, as a hint. */
function hostRange(address: string): [string, string] | null {
  const m = /^(\d+)\.(\d+)\.(\d+)\.(\d+)\/(\d+)$/.exec(address.trim());
  if (!m) return null;
  const len = Number(m[5]);
  if (len < 8 || len > 30) return null;
  const ip = m.slice(1, 5).reduce((a, o) => a * 256 + Number(o), 0);
  const size = 2 ** (32 - len);
  const base = Math.floor(ip / size) * size;
  const dotted = (n: number) => [24, 16, 8, 0].map((s) => Math.floor(n / 2 ** s) % 256).join(".");
  return [dotted(base + 1), dotted(base + size - 2)];
}

export function RouterSettings({ tab, draft, edit }: Props) {
  const setIface = (name: string, patch: Partial<GenericRouterInterface>) =>
    edit({ ...draft, interfaces: draft.interfaces.map((i) => (i.name === name ? { ...i, ...patch } : i)) });
  const statics = draft.interfaces.filter((i) => i.mode === "static");

  if (tab === "interfaces") {
    return (
      <div className="space-y-4">
        <Section title="Interfaces"
          hint={<>Give each port a fixed address with its prefix length (<span className="font-mono">192.168.1.1/24</span>),
            or let it ask a DHCP server, like an Internet connection. For NAT, mark the LAN ports <b>inside</b> and the
            Internet port <b>outside</b>.</>}>
          <Table head={["Port", "On", "Description", "Address", "", "NAT"]}>
            {draft.interfaces.map((i) => (
              <tr key={i.name}>
                <td className={TD + " font-mono"}>{i.name}</td>
                <td className={TD}><Check label={`${i.name} enabled`} checked={i.enabled}
                  onChange={(v) => setIface(i.name, { enabled: v })} /></td>
                <td className={TD}><input aria-label={`${i.name} description`} className={INPUT + " w-36 font-sans"}
                  maxLength={80} value={i.description} placeholder="—"
                  onChange={(e) => setIface(i.name, { description: e.target.value })} /></td>
                <td className={TD}>
                  <select aria-label={`${i.name} addressing`} className={SELECT} value={i.mode}
                    onChange={(e) => setIface(i.name, { mode: e.target.value as GenericRouterInterface["mode"] })}>
                    <option value="none">no address</option>
                    <option value="static">fixed address</option>
                    <option value="dhcp">DHCP client</option>
                  </select>
                </td>
                <td className={TD}>
                  {i.mode === "static" && <input aria-label={`${i.name} address`} className={INPUT + " w-40"}
                    value={i.address} placeholder="192.168.1.1/24"
                    onChange={(e) => setIface(i.name, { address: e.target.value })} />}
                </td>
                <td className={TD}>
                  <select aria-label={`${i.name} NAT role`} className={SELECT} value={i.nat}
                    onChange={(e) => setIface(i.name, { nat: e.target.value as GenericRouterInterface["nat"] })}>
                    <option value="none">—</option>
                    <option value="inside">inside</option>
                    <option value="outside">outside</option>
                  </select>
                </td>
              </tr>
            ))}
          </Table>
        </Section>
        <Section title="LLDP (802.1AB)" hint="Tells neighbours the router's name, port and address, and lists theirs on the Status tab.">
          <Check label="LLDP on" checked={draft.lldp} onChange={(v) => edit({ ...draft, lldp: v })}>LLDP on</Check>
        </Section>
      </div>
    );
  }

  if (tab === "routes") {
    return (
      <Section title="Static routes"
        hint="Networks the router can't see directly, and the next router towards each. 0.0.0.0/0 is the default route. A DHCP client port adds the default route its server gives.">
        <RouteTable routes={draft.routes} onChange={(routes) => edit({ ...draft, routes })} />
      </Section>
    );
  }

  if (tab === "dhcp") {
    return (
      <Section title="DHCP server"
        hint="Hands out addresses on a LAN port, with the port's address as the default gateway. Only ports with a fixed address can serve.">
        <Table head={["Port", "Serve", "First address", "Last address", "DNS server"]}
          empty="Give a port a fixed address on the Interfaces tab first.">
          {statics.map((i) => {
            const pool = draft.dhcp.find((d) => d.interface === i.name);
            const range = hostRange(i.address);
            const set = (patch: Partial<NonNullable<typeof pool>>) => edit({ ...draft,
              dhcp: draft.dhcp.map((d) => (d.interface === i.name ? { ...d, ...patch } : d)) });
            return (
              <tr key={i.name}>
                <td className={TD + " font-mono"}>{i.name} <span className="text-fg-subtle">{i.address}</span></td>
                <td className={TD}><Check label={`DHCP server on ${i.name}`} checked={Boolean(pool)}
                  onChange={(v) => edit({ ...draft, dhcp: v
                    ? [...draft.dhcp, { interface: i.name, start: range ? range[0].replace(/\.\d+$/, ".100") : "",
                        end: range ? range[0].replace(/\.\d+$/, ".199") : "", dns: "" }]
                    : draft.dhcp.filter((d) => d.interface !== i.name) })} /></td>
                <td className={TD}><input aria-label={`${i.name} first address`} className={INPUT + " w-32"} disabled={!pool}
                  value={pool?.start ?? ""} placeholder={range?.[0]} onChange={(e) => set({ start: e.target.value })} /></td>
                <td className={TD}><input aria-label={`${i.name} last address`} className={INPUT + " w-32"} disabled={!pool}
                  value={pool?.end ?? ""} placeholder={range?.[1]} onChange={(e) => set({ end: e.target.value })} /></td>
                <td className={TD}><input aria-label={`${i.name} DNS server`} className={INPUT + " w-32"} disabled={!pool}
                  value={pool?.dns ?? ""} placeholder="optional" onChange={(e) => set({ dns: e.target.value })} /></td>
              </tr>
            );
          })}
        </Table>
      </Section>
    );
  }

  if (tab === "nat") {
    const outside = draft.interfaces.filter((i) => i.nat === "outside");
    const inside = draft.interfaces.filter((i) => i.nat === "inside");
    const fw = draft.nat.forwards;
    const setFw = (k: number, patch: Partial<(typeof fw)[number]>) =>
      edit({ ...draft, nat: { ...draft.nat, forwards: fw.map((f, j) => (j === k ? { ...f, ...patch } : f)) } });
    return (
      <div className="grid gap-5 lg:grid-cols-2">
        <Section title="Masquerade (PAT)"
          hint={<>Inside ports: <span className="font-mono">{inside.map((i) => i.name).join(", ") || "none"}</span>.
            Outside port: <span className="font-mono">{outside.map((i) => i.name).join(", ") || "none"}</span>.
            Set them on the Interfaces tab. Every inside address shares the outside port&apos;s address, told apart by port numbers.</>}>
          <Check label="Masquerade" checked={draft.nat.masquerade}
            onChange={(v) => edit({ ...draft, nat: { ...draft.nat, masquerade: v } })}>
            Translate inside addresses to the outside port&apos;s address</Check>
        </Section>
        <Section title="Port forwarding"
          hint="Lets the outside reach a server inside: connections to a port of the outside address go to an inside address. Needs a fixed address on the outside port.">
          <Table head={["Protocol", "Outside port", "To address", "To port", ""]}>
            {fw.map((f, k) => (
              <tr key={k}>
                <td className={TD}>
                  <select aria-label={`Forward ${k + 1} protocol`} className={SELECT} value={f.protocol}
                    onChange={(e) => setFw(k, { protocol: e.target.value as "tcp" | "udp" })}>
                    <option value="tcp">TCP</option><option value="udp">UDP</option>
                  </select>
                </td>
                <td className={TD}><input aria-label={`Forward ${k + 1} outside port`} className={INPUT + " w-20"} inputMode="numeric"
                  value={Number.isNaN(f.port) ? "" : f.port} onChange={(e) => setFw(k, { port: num(e.target.value) })} /></td>
                <td className={TD}><input aria-label={`Forward ${k + 1} inside address`} className={INPUT + " w-32"}
                  value={f.to} placeholder="192.168.1.10" onChange={(e) => setFw(k, { to: e.target.value })} /></td>
                <td className={TD}><input aria-label={`Forward ${k + 1} inside port`} className={INPUT + " w-20"} inputMode="numeric"
                  value={Number.isNaN(f.to_port) ? "" : f.to_port} onChange={(e) => setFw(k, { to_port: num(e.target.value) })} /></td>
                <td className={TD}><RemoveButton label={`Remove forward ${k + 1}`}
                  onClick={() => edit({ ...draft, nat: { ...draft.nat, forwards: fw.filter((_, j) => j !== k) } })} /></td>
              </tr>
            ))}
          </Table>
          <AddButton disabled={fw.length >= 16}
            onClick={() => edit({ ...draft, nat: { ...draft.nat, forwards: [...fw, { protocol: "tcp", port: 80, to: "", to_port: 80 }] } })}>
            Add forward</AddButton>
        </Section>
      </div>
    );
  }

  if (tab === "ospf") {
    const o = draft.ospf;
    const setO = (patch: Partial<typeof o>) => edit({ ...draft, ospf: { ...o, ...patch } });
    return (
      <Section title="OSPF"
        hint="Routers running OSPF on a shared link become neighbours and learn each other's networks. A passive port advertises its network but looks for no neighbours (use it for LANs).">
        <div className="mb-3 flex flex-wrap items-center gap-4">
          <Check label="OSPF on" checked={o.enabled} onChange={(v) => setO({ enabled: v })}>OSPF on</Check>
          <label className="flex items-center gap-2">
            <span className="text-fg-muted">Router ID</span>
            <input className={INPUT + " w-32"} value={o.router_id} disabled={!o.enabled} placeholder="automatic"
              onChange={(e) => setO({ router_id: e.target.value })} />
          </label>
          <Check label="Advertise a default route" checked={o.advertise_default} disabled={!o.enabled}
            onChange={(v) => setO({ advertise_default: v })}>Advertise my default route</Check>
        </div>
        <Table head={["Port", "Run OSPF", "Area", "Passive"]} empty="OSPF runs on ports with a fixed address: set one on the Interfaces tab.">
          {statics.map((i) => {
            const oi = o.interfaces.find((x) => x.name === i.name);
            const set = (patch: Partial<NonNullable<typeof oi>>) =>
              setO({ interfaces: o.interfaces.map((x) => (x.name === i.name ? { ...x, ...patch } : x)) });
            return (
              <tr key={i.name}>
                <td className={TD + " font-mono"}>{i.name} <span className="text-fg-subtle">{i.address}</span></td>
                <td className={TD}><Check label={`OSPF on ${i.name}`} checked={Boolean(oi)} disabled={!o.enabled}
                  onChange={(v) => setO({ interfaces: v ? [...o.interfaces, { name: i.name, area: 0, passive: false }]
                    : o.interfaces.filter((x) => x.name !== i.name) })} /></td>
                <td className={TD}><input aria-label={`${i.name} OSPF area`} className={INPUT + " w-20"} inputMode="numeric"
                  disabled={!oi || !o.enabled} value={oi ? (Number.isNaN(oi.area) ? "" : oi.area) : ""}
                  onChange={(e) => set({ area: num(e.target.value) })} /></td>
                <td className={TD}><Check label={`${i.name} passive`} checked={Boolean(oi?.passive)} disabled={!oi || !o.enabled}
                  onChange={(v) => set({ passive: v })} /></td>
              </tr>
            );
          })}
        </Table>
      </Section>
    );
  }

  // Firewall
  const lists = draft.firewall;
  const taken = new Set(lists.map((l) => `${l.interface}:${l.direction}`));
  const setList = (k: number, patch: Partial<(typeof lists)[number]>) =>
    edit({ ...draft, firewall: lists.map((l, j) => (j === k ? { ...l, ...patch } : l)) });
  const setRule = (k: number, r: number, patch: Partial<GenericFirewallRule>) =>
    setList(k, { rules: lists[k].rules.map((x, j) => (j === r ? { ...x, ...patch } : x)) });
  const move = (k: number, r: number, by: number) => {
    const rules = [...lists[k].rules];
    [rules[r], rules[r + by]] = [rules[r + by], rules[r]];
    setList(k, { rules });
  };
  return (
    <Section title="Firewall"
      hint="Rules for the packets coming in or going out of a port, checked top to bottom: the first rule that matches decides. Packets no rule matches get the list's default. Source and destination: any, an address or a network (10.0.0.0/24).">
      <div className="space-y-3">
        {lists.map((l, k) => (
          <div key={`${l.interface}:${l.direction}`} className="rounded-lg border border-line p-2.5">
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <span className="font-semibold">Packets {l.direction === "in" ? "coming in on" : "going out of"}{" "}
                <span className="font-mono">{l.interface}</span></span>
              <span className="text-fg-muted">· otherwise</span>
              <select aria-label={`${l.interface} ${l.direction} default`} className={SELECT} value={l.default}
                onChange={(e) => setList(k, { default: e.target.value as "allow" | "deny" })}>
                <option value="allow">allow</option><option value="deny">deny</option>
              </select>
              <span className="ml-auto"><RemoveButton label={`Remove the ${l.interface} ${l.direction} rules`}
                onClick={() => edit({ ...draft, firewall: lists.filter((_, j) => j !== k) })} /></span>
            </div>
            <Table head={["#", "Action", "Protocol", "Source", "Destination", "Port", ""]}>
              {l.rules.map((r, j) => (
                <tr key={j}>
                  <td className={TD + " text-fg-subtle"}>{j + 1}</td>
                  <td className={TD}>
                    <select aria-label={`Rule ${j + 1} action`} className={SELECT} value={r.action}
                      onChange={(e) => setRule(k, j, { action: e.target.value as "allow" | "deny" })}>
                      <option value="allow">allow</option><option value="deny">deny</option>
                    </select>
                  </td>
                  <td className={TD}>
                    <select aria-label={`Rule ${j + 1} protocol`} className={SELECT} value={r.protocol}
                      onChange={(e) => setRule(k, j, { protocol: e.target.value as GenericFirewallRule["protocol"],
                        port: e.target.value === "tcp" || e.target.value === "udp" ? r.port : null })}>
                      <option value="any">any</option><option value="icmp">ICMP</option>
                      <option value="tcp">TCP</option><option value="udp">UDP</option>
                    </select>
                  </td>
                  <td className={TD}><input aria-label={`Rule ${j + 1} source`} className={INPUT + " w-32"} value={r.source}
                    onChange={(e) => setRule(k, j, { source: e.target.value })} /></td>
                  <td className={TD}><input aria-label={`Rule ${j + 1} destination`} className={INPUT + " w-32"} value={r.destination}
                    onChange={(e) => setRule(k, j, { destination: e.target.value })} /></td>
                  <td className={TD}><input aria-label={`Rule ${j + 1} destination port`} className={INPUT + " w-16"} inputMode="numeric"
                    disabled={r.protocol !== "tcp" && r.protocol !== "udp"} placeholder="any"
                    value={r.port === null || Number.isNaN(r.port) ? "" : r.port}
                    onChange={(e) => setRule(k, j, { port: e.target.value.trim() ? num(e.target.value) : null })} /></td>
                  <td className={TD + " whitespace-nowrap"}>
                    <button type="button" data-ripple aria-label={`Move rule ${j + 1} up`} disabled={j === 0}
                      onClick={() => move(k, j, -1)} className="rounded p-1 text-fg-muted hover:text-fg disabled:opacity-30">
                      <ArrowUp size={12} aria-hidden="true" /></button>
                    <button type="button" data-ripple aria-label={`Move rule ${j + 1} down`} disabled={j === l.rules.length - 1}
                      onClick={() => move(k, j, 1)} className="rounded p-1 text-fg-muted hover:text-fg disabled:opacity-30">
                      <ArrowDown size={12} aria-hidden="true" /></button>
                    <RemoveButton label={`Remove rule ${j + 1}`}
                      onClick={() => setList(k, { rules: l.rules.filter((_, x) => x !== j) })} />
                  </td>
                </tr>
              ))}
            </Table>
            <AddButton disabled={l.rules.length >= 32}
              onClick={() => setList(k, { rules: [...l.rules, { action: "deny", protocol: "any", source: "any", destination: "any", port: null }] })}>
              Add rule</AddButton>
          </div>
        ))}
      </div>
      <AddList ports={draft.interfaces.map((i) => i.name)} taken={taken}
        onAdd={(name, direction) => edit({ ...draft, firewall: [...lists,
          { interface: name, direction, default: "allow", rules: [] }] })} />
    </Section>
  );
}

/** Pick a port and a direction, then add a rule list for them. */
function AddList({ ports, taken, onAdd }: {
  ports: string[]; taken: Set<string>; onAdd: (port: string, direction: "in" | "out") => void;
}) {
  const [port, setPort] = useState(ports[0]);
  const [direction, setDirection] = useState<"in" | "out">("in");
  const used = taken.has(`${port}:${direction}`);
  return (
    <div className="mt-3 flex flex-wrap items-center gap-2">
      <span className="text-fg-muted">New rule list for packets</span>
      <select aria-label="Direction" className={SELECT} value={direction}
        onChange={(e) => setDirection(e.target.value as "in" | "out")}>
        <option value="in">coming in on</option><option value="out">going out of</option>
      </select>
      <select aria-label="Port" className={SELECT + " font-mono"} value={port} onChange={(e) => setPort(e.target.value)}>
        {ports.map((p) => <option key={p} value={p}>{p}</option>)}
      </select>
      <button type="button" data-ripple disabled={used} title={used ? "That port and direction have rules already" : undefined}
        onClick={() => onAdd(port, direction)}
        className="rounded border border-line px-2 py-1 text-accent hover:bg-overlay disabled:opacity-40">Add</button>
    </div>
  );
}
