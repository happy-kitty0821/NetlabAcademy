"use client";

import { useEffect, useId, useRef, useState } from "react";
import { CheckCircle2, X } from "lucide-react";
import {
  HUB_PORTS, isGenericDevice, type DeviceNode, type DeviceNodeData, type HostIpv6Settings,
} from "@/lib/deviceTypes";
import type { LiveDevice } from "@/lib/simulation-api";

function validateAddress(ip: string): string {
  if (!ip.trim()) return "";
  const octets = ip.trim().split(".");
  if (octets.length !== 4 || octets.some((o) => o === "" || isNaN(Number(o)) || Number(o) > 255)) return "Invalid IP";
  return "";
}

function validateIp(ip: string): string {
  if (!ip) return "";
  const parts = ip.trim().split("/");
  if (parts.length !== 2) return "Use CIDR: 192.168.1.1/24";
  const prefix = parseInt(parts[1]);
  if (isNaN(prefix) || prefix < 0 || prefix > 32) return "Prefix must be 0–32";
  const octets = parts[0].split(".");
  if (octets.length !== 4 || octets.some((o) => o === "" || isNaN(Number(o)) || Number(o) > 255)) return "Invalid IP";
  return "";
}

/** An IPv6 address in any valid spelling (2001:db8::1, ::1, FE80::1). */
function isIpv6(text: string): boolean {
  const a = text.trim();
  if (!/^[0-9a-fA-F:]+$/.test(a) || a.split("::").length > 2) return false;
  const [head, tail] = a.includes("::") ? a.split("::") : [a, undefined];
  const groups = (part: string) => (part === "" ? [] : part.split(":"));
  const all = [...groups(head), ...(tail === undefined ? [] : groups(tail))];
  if (all.some((g) => g.length === 0 || g.length > 4)) return false;
  return tail === undefined ? all.length === 8 : all.length <= 7;
}

function validateIpv6Address(text: string): string {
  if (!text.trim()) return "";
  const [addr, plen, extra] = text.trim().split("/");
  if (plen === undefined || extra !== undefined) return "Add the prefix length: 2001:DB8:1::10/64";
  const n = Number(plen);
  if (!/^\d+$/.test(plen) || n < 1 || n > 128) return "Prefix length must be 1–128";
  if (!isIpv6(addr)) return "Invalid IPv6 address";
  if (/^fe[89ab]/i.test(addr) || /^ff/i.test(addr)) return "Use a global or unique local address";
  return "";
}

function validateIpv6Gateway(text: string): string {
  if (!text.trim()) return "";
  return isIpv6(text) ? "" : "Invalid IPv6 address";
}

const INPUT = "w-full rounded-md border bg-panel px-2.5 py-1.5 font-mono text-[13px] text-fg outline-none " +
  "focus:border-accent disabled:cursor-not-allowed disabled:bg-surface disabled:text-fg-subtle";

/**
 * Hostname of a device placed on the canvas and, for PCs and servers, how
 * it gets its address: Static (address, gateway, DNS server) or DHCP.
 * While the lab runs, the dialog opens with the device's live values and
 * Save applies the change to the running device too.
 */
export function NodeConfigPopup({ node, live, running = false, onSave, onClose, minPorts = 0 }: {
  node: DeviceNode;
  /** The running device's live state (address it has now, DHCP or not). */
  live?: LiveDevice;
  running?: boolean;
  /** A hub: the highest port number with a cable (it can't shrink below it). */
  minPorts?: number;
  onSave: (id: string, patch: Partial<DeviceNodeData>) => void;
  onClose: () => void;
}) {
  const [hostname, setHostname] = useState(String(live?.hostname || node.data.hostname || ""));
  const [mode,     setMode]     = useState<"static" | "dhcp">(
    (live ? live.dhcp : node.data.dhcp) ? "dhcp" : "static");
  const [ip,       setIp]       = useState(String((live && !live.dhcp ? live.ip : node.data.ip) ?? ""));
  const [gateway,  setGateway]  = useState(String((live && !live.dhcp ? live.gateway : node.data.gateway) ?? ""));
  const [dns,      setDns]      = useState(String((live ? live.dns : node.data.dns) ?? ""));
  const dhcp = mode === "dhcp";
  const dnsErr = dhcp ? "" : validateAddress(dns);
  const gwErr = dhcp ? "" : validateAddress(gateway);
  const [ipErr,    setIpErr]    = useState("");
  const isPhone = node.data.catalogId === "ip-phone";
  const isCloud = node.data.catalogId === "internet-cloud";
  const isHub = node.data.catalogId === "generic-hub";
  const isHost = node.data.model === "host" && !isPhone && !isCloud && !isHub;
  // IPv6 on PCs and the Server appliance (CUCM is IPv4-only).
  const takesIpv6 = isHost && node.data.catalogId !== "cisco-cucm";
  const v6Saved: HostIpv6Settings | undefined = live ? (live.ipv6 ?? undefined) : node.data.config?.ipv6;
  const [v6Mode, setV6Mode] = useState<"off" | "static" | "auto">(
    !v6Saved ? "off" : v6Saved.auto ? "auto" : "static");
  const [v6Address, setV6Address] = useState(v6Saved?.address ?? "");
  const [v6Gateway, setV6Gateway] = useState(v6Saved?.gateway ?? "");
  const [v6Dns, setV6Dns] = useState(v6Saved?.dns ?? "");
  const v6DnsErr = v6Mode !== "off" ? validateIpv6Gateway(v6Dns) : "";
  const v6AddrErr = v6Mode === "static" ? validateIpv6Address(v6Address) : "";
  const v6GwErr = v6Mode === "static" ? validateIpv6Gateway(v6Gateway) : "";
  const v6Current = live?.ipv6?.current ?? null;
  const [ports, setPorts] = useState<number>(node.data.ports ?? 8);
  const first  = useRef<HTMLInputElement>(null);
  const ids    = useId();

  useEffect(() => { first.current?.focus(); }, []);
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  const invalid = Boolean(isHost && !dhcp && ((ip && ipErr) || dnsErr || gwErr))
    || Boolean(takesIpv6 && (v6AddrErr || v6GwErr || v6DnsErr));
  function save() {
    if (invalid) return;
    const name = hostname.trim() || String(node.data.hostname);
    if (isHub) {
      onSave(node.id, running ? { hostname: name } : { hostname: name, ports });
      return;
    }
    if (!isHost) {
      onSave(node.id, { hostname: name });
      return;
    }
    onSave(node.id, {
      ...(dhcp
        // DHCP: the address, gateway and DNS server come from the DHCP server.
        ? { hostname: name, dhcp: true, ip: undefined, gateway: undefined, dns: undefined }
        : { hostname: name, dhcp: undefined, ip: ip.trim() || undefined,
            gateway: gateway.trim() || undefined, dns: dns.trim() || undefined }),
      ...(takesIpv6 ? { config: withIpv6(node.data.config, ipv6Settings()) } : {}),
    });
  }

  function ipv6Settings(): HostIpv6Settings | undefined {
    const dnsServer = v6Dns.trim() ? { dns: v6Dns.trim() } : {};
    if (v6Mode === "auto") return { address: null, gateway: null, auto: true, ...dnsServer };
    if (v6Mode === "static" && (v6Address.trim() || v6Gateway.trim() || v6Dns.trim())) {
      return { address: v6Address.trim() || null, gateway: v6Gateway.trim() || null, auto: false, ...dnsServer };
    }
    return undefined;
  }

  const model = node.data.catalogId === "cisco-server" ? "Server"
    : node.data.catalogId === "cisco-cucm" ? "CUCM" : isPhone ? "IP Phone" : isCloud ? "Internet (simulated ISP)"
    : isHub ? "Hub" : node.data.catalogId === "generic-switch" ? "Generic Switch"
    : node.data.catalogId === "generic-router" ? "Generic Router"
    : isHost ? "PC / Host" : (node.data.catalogId === "cisco-9500" || node.data.catalogId === "cisco-9300") ? "Multilayer Switch"
    : node.data.model === "switch" ? "Switch" : "Router";

  return (
    <div className="absolute inset-0 z-50 flex items-center justify-center bg-fg/40"
      onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div role="dialog" aria-modal="true" aria-labelledby={`${ids}-title`}
        className="max-h-[calc(100%-2rem)] w-80 overflow-y-auto rounded-xl border border-line bg-panel shadow-xl"
        onKeyDown={(e) => { if (e.key === "Enter") save(); }}>
        <div className="flex items-center justify-between border-b border-line px-4 py-3">
          <div>
            <h2 id={`${ids}-title`} className="text-sm font-bold text-fg">Configure device</h2>
            <p className="mt-0.5 text-[11px] text-fg-muted">{model}</p>
          </div>
          <button onClick={onClose} aria-label="Close" className="rounded-md p-1.5 text-fg-muted hover:bg-overlay">
            <X size={14} />
          </button>
        </div>

        <div className="flex flex-col gap-3 px-4 py-3.5">
          <Field id={`${ids}-host`} label="Hostname">
            <input id={`${ids}-host`} ref={first} type="text" value={hostname}
              onChange={(e) => setHostname(e.target.value)} placeholder="SW1" className={INPUT + " border-line"} />
          </Field>
          {isHost && (
            <>
              <fieldset className="flex flex-col gap-1">
                <legend className="mb-1 text-[11px] font-semibold text-fg">IP configuration</legend>
                <div className="flex gap-4 text-[13px] text-fg">
                  {(["static", "dhcp"] as const).map((m) => (
                    <label key={m} className="flex cursor-pointer items-center gap-1.5">
                      <input type="radio" name={`${ids}-mode`} value={m} checked={mode === m}
                        onChange={() => setMode(m)} className="accent-accent" />
                      {m === "dhcp" ? "DHCP" : "Static"}
                    </label>
                  ))}
                </div>
                {dhcp && (
                  <span className="text-[11px] text-fg-subtle">
                    {running ? "Asks the DHCP server for an address when you save, and at every Start."
                             : "Asks the DHCP server for an address at every Start."}
                  </span>
                )}
              </fieldset>
              <Field id={`${ids}-ip`} label="IP address (CIDR)" error={dhcp ? "" : ipErr}
                hint={dhcp ? (live?.autoconfigured ? "No DHCP server answered: an automatic address" : "From DHCP") : "e.g. 192.168.1.1/24 — or leave empty and use ipconfig in the console"}>
                <input id={`${ids}-ip`} type="text" value={dhcp ? (live?.ip ?? "") : ip}
                  disabled={dhcp} aria-invalid={Boolean(ipErr)}
                  onChange={(e) => { setIp(e.target.value); setIpErr(validateIp(e.target.value)); }}
                  placeholder="192.168.1.1/24" className={INPUT + (!dhcp && ipErr ? " border-danger" : " border-line")} />
              </Field>
              <Field id={`${ids}-gw`} label="Default gateway" error={gwErr} hint={dhcp ? "From DHCP" : "Optional"}>
                <input id={`${ids}-gw`} type="text" value={dhcp ? (live?.gateway ?? "") : gateway}
                  disabled={dhcp} onChange={(e) => setGateway(e.target.value)}
                  placeholder="192.168.1.254" className={INPUT + (gwErr ? " border-danger" : " border-line")} />
              </Field>
              <Field id={`${ids}-dns`} label="DNS server" error={dnsErr}
                hint={dhcp ? "From DHCP" : "Optional — a server's address, used by nslookup and ping by name"}>
                <input id={`${ids}-dns`} type="text" value={dhcp ? "" : dns} disabled={dhcp}
                  aria-invalid={Boolean(dnsErr)} onChange={(e) => setDns(e.target.value)}
                  placeholder="192.168.1.100" className={INPUT + (dnsErr ? " border-danger" : " border-line")} />
              </Field>
            </>
          )}
          {takesIpv6 && (
            <>
              <fieldset className="flex flex-col gap-1 border-t border-line pt-3">
                <legend className="mb-1 text-[11px] font-semibold text-fg">IPv6 configuration</legend>
                <div className="flex flex-wrap gap-x-4 gap-y-1 text-[13px] text-fg">
                  {(["off", "static", "auto"] as const).map((m) => (
                    <label key={m} className="flex cursor-pointer items-center gap-1.5">
                      <input type="radio" name={`${ids}-v6mode`} value={m} checked={v6Mode === m}
                        onChange={() => setV6Mode(m)} className="accent-accent" />
                      {m === "off" ? "Off" : m === "static" ? "Static" : "Automatic"}
                    </label>
                  ))}
                </div>
                {v6Mode === "auto" && (
                  <span className="text-[11px] text-fg-subtle">
                    SLAAC: the address is built from the prefix a router advertises (ipv6 unicast-routing),
                    and that router becomes the default gateway.
                  </span>
                )}
              </fieldset>
              {v6Mode !== "off" && (
                <>
                  <Field id={`${ids}-v6ip`} label="IPv6 address" error={v6AddrErr}
                    hint={v6Mode === "auto"
                      ? (v6Current?.addresses.length ? "From router advertisements" : "Waiting for a router advertisement")
                      : "e.g. 2001:DB8:1::10/64 — or use ipv6config in the console"}>
                    <input id={`${ids}-v6ip`} type="text"
                      value={v6Mode === "auto" ? (v6Current?.addresses.join(", ") ?? "") : v6Address}
                      disabled={v6Mode === "auto"} aria-invalid={Boolean(v6AddrErr)}
                      onChange={(e) => setV6Address(e.target.value)} placeholder="2001:DB8:1::10/64"
                      className={INPUT + (v6AddrErr ? " border-danger" : " border-line")} />
                  </Field>
                  <Field id={`${ids}-v6gw`} label="IPv6 default gateway" error={v6GwErr}
                    hint={v6Mode === "auto" ? "From router advertisements" : "Optional — the router's link-local or global address"}>
                    <input id={`${ids}-v6gw`} type="text"
                      value={v6Mode === "auto" ? (v6Current?.gateway ?? "") : v6Gateway}
                      disabled={v6Mode === "auto"} aria-invalid={Boolean(v6GwErr)}
                      onChange={(e) => setV6Gateway(e.target.value)} placeholder="FE80::1"
                      className={INPUT + (v6GwErr ? " border-danger" : " border-line")} />
                  </Field>
                  <Field id={`${ids}-v6dns`} label="IPv6 DNS server" error={v6DnsErr}
                    hint="Optional — asked when there is no IPv4 DNS server or it doesn't answer">
                    <input id={`${ids}-v6dns`} type="text" value={v6Dns} aria-invalid={Boolean(v6DnsErr)}
                      onChange={(e) => setV6Dns(e.target.value)} placeholder="2001:DB8:1::100"
                      className={INPUT + (v6DnsErr ? " border-danger" : " border-line")} />
                  </Field>
                </>
              )}
            </>
          )}
          {isHub && (
            <Field id={`${ids}-ports`} label="Ports"
              hint={running ? "Stop the lab to change the number of ports." : minPorts > 4
                ? `ethernet${minPorts} has a cable: remove it to choose fewer ports.` : undefined}>
              <select id={`${ids}-ports`} value={ports} disabled={running}
                onChange={(e) => setPorts(Number(e.target.value))} className={INPUT + " border-line"}>
                {HUB_PORTS.map((n) => <option key={n} value={n} disabled={n < minPorts}>{n} ports</option>)}
              </select>
            </Field>
          )}
          {isGenericDevice(node.data.catalogId) && !isHub && (
            <p className="text-[11px] leading-relaxed text-fg-subtle">
              A vendor-neutral device with no console: start the lab, then open its Settings from the
              inspector.
            </p>
          )}
          {isPhone && (
            <p className="text-[11px] leading-relaxed text-fg-subtle">
              An IP phone takes its address by DHCP, in the voice VLAN its switch port gives it
              (<span className="font-mono">switchport voice vlan</span>). Cable <span className="font-mono">SW</span> to
              the switch and a PC to <span className="font-mono">PC</span>.
            </p>
          )}
          {running && (
            <p className="text-[11px] text-fg-subtle">The lab is running: Save applies this to the device now.</p>
          )}
        </div>

        <div className="flex gap-2 px-4 pb-4">
          <button onClick={save} disabled={invalid}
            className="flex flex-1 items-center justify-center gap-1.5 rounded-md border border-ok bg-ok py-2 text-[13px] font-semibold text-white disabled:opacity-40">
            <CheckCircle2 size={13} aria-hidden="true" /> Save
          </button>
          <button onClick={onClose}
            className="rounded-md border border-line px-4 py-2 text-[13px] text-fg-muted hover:bg-surface">
            Skip
          </button>
        </div>
      </div>
    </div>
  );
}

/** A PC's saved state with its IPv6 settings replaced (or removed). */
function withIpv6(config: DeviceNodeData["config"], ipv6: HostIpv6Settings | undefined): DeviceNodeData["config"] {
  // eslint-disable-next-line @typescript-eslint/no-unused-vars
  const { ipv6: _old, ...rest } = config ?? {};
  const next = ipv6 ? { ...rest, ipv6 } : rest;
  return Object.keys(next).length ? next : undefined;
}

function Field({ id, label, hint, error, children }: {
  id: string; label: string; hint?: string; error?: string; children: React.ReactNode;
}) {
  return (
    <div className="flex flex-col gap-1">
      <label htmlFor={id} className="text-[11px] font-semibold text-fg">{label}</label>
      {children}
      {error ? <span className="text-[11px] text-danger">{error}</span>
             : hint && <span className="text-[11px] text-fg-subtle">{hint}</span>}
    </div>
  );
}
