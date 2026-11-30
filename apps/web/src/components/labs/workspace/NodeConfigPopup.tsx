"use client";

import { useEffect, useId, useRef, useState } from "react";
import { CheckCircle2, X } from "lucide-react";
import type { DeviceNode, DeviceNodeData } from "@/lib/deviceTypes";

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

const INPUT = "w-full rounded-md border bg-panel px-2.5 py-1.5 font-mono text-[13px] text-fg outline-none focus:border-accent";

/** Hostname (and, for PCs and servers, address, gateway and DNS server) of a device placed on the canvas. */
export function NodeConfigPopup({ node, onSave, onClose }: {
  node: DeviceNode;
  onSave: (id: string, patch: Partial<DeviceNodeData>) => void;
  onClose: () => void;
}) {
  const [hostname, setHostname] = useState(String(node.data.hostname ?? ""));
  const [ip,       setIp]       = useState(String(node.data.ip ?? ""));
  const [gateway,  setGateway]  = useState(String(node.data.gateway ?? ""));
  const [dns,      setDns]      = useState(String(node.data.dns ?? ""));
  const dnsErr = validateAddress(dns);
  const [ipErr,    setIpErr]    = useState("");
  const isHost = node.data.model === "host";
  const first  = useRef<HTMLInputElement>(null);
  const ids    = useId();

  useEffect(() => { first.current?.focus(); }, []);
  useEffect(() => {
    const h = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", h);
    return () => window.removeEventListener("keydown", h);
  }, [onClose]);

  const invalid = Boolean(isHost && ((ip && ipErr) || dnsErr));
  function save() {
    if (invalid) return;
    onSave(node.id, {
      hostname: hostname.trim() || String(node.data.hostname),
      ip:      isHost ? (ip.trim() || undefined) : undefined,
      gateway: isHost ? (gateway.trim() || undefined) : undefined,
      dns:     isHost ? (dns.trim() || undefined) : undefined,
    });
  }

  const model = node.data.catalogId === "cisco-server" ? "Server" : isHost ? "PC / Host" : node.data.model === "switch" ? "Switch" : "Router";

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
              <Field id={`${ids}-ip`} label="IP address (CIDR)" error={ipErr}
                hint="e.g. 192.168.1.1/24 — or leave empty and use ipconfig in the console">
                <input id={`${ids}-ip`} type="text" value={ip} aria-invalid={Boolean(ipErr)}
                  onChange={(e) => { setIp(e.target.value); setIpErr(validateIp(e.target.value)); }}
                  placeholder="192.168.1.1/24" className={INPUT + (ipErr ? " border-danger" : " border-line")} />
              </Field>
              <Field id={`${ids}-gw`} label="Default gateway" hint="Optional">
                <input id={`${ids}-gw`} type="text" value={gateway} onChange={(e) => setGateway(e.target.value)}
                  placeholder="192.168.1.254" className={INPUT + " border-line"} />
              </Field>
              <Field id={`${ids}-dns`} label="DNS server" error={dnsErr}
                hint="Optional — a server's address, used by nslookup and ping by name">
                <input id={`${ids}-dns`} type="text" value={dns} aria-invalid={Boolean(dnsErr)}
                  onChange={(e) => setDns(e.target.value)}
                  placeholder="192.168.1.100" className={INPUT + (dnsErr ? " border-danger" : " border-line")} />
              </Field>
            </>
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
