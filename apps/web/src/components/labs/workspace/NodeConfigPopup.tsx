"use client";

import { useEffect, useId, useRef, useState } from "react";
import { CheckCircle2, X } from "lucide-react";
import { HUB_PORTS, isGenericDevice, type DeviceNode, type DeviceNodeData } from "@/lib/deviceTypes";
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
  const [ports, setPorts] = useState<number>(node.data.ports ?? 8);
  const first  = useRef<HTMLInputElement>(null);
  const ids    = useId();

  useEffect(() => { first.current?.focus(); }, []);
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  const invalid = Boolean(isHost && !dhcp && ((ip && ipErr) || dnsErr || gwErr));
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
    onSave(node.id, dhcp
      // DHCP: the address, gateway and DNS server come from the DHCP server.
      ? { hostname: name, dhcp: true, ip: undefined, gateway: undefined, dns: undefined }
      : { hostname: name, dhcp: undefined, ip: ip.trim() || undefined,
          gateway: gateway.trim() || undefined, dns: dns.trim() || undefined });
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
        className="w-80 rounded-xl border border-line bg-panel shadow-xl"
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
                hint={dhcp ? "From DHCP" : "e.g. 192.168.1.1/24 — or leave empty and use ipconfig in the console"}>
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
