"use client";

/**
 * ServerDnsTab — the DNS tab of the Server appliance's Services panel:
 * zones, the forwarder and the records (edited as a draft, sent by the
 * panel's Save), then what the server did: its query log and the answers
 * it keeps from the forwarder.
 */

import { useId } from "react";
import { Plus, RefreshCw, Trash2 } from "lucide-react";
import { DNS_TYPES, type DNSRecordData, type DNSServiceData, type DNSType } from "@/lib/simulation-api";

const INPUT = "w-full min-w-0 rounded border border-line bg-panel px-1.5 py-1 font-mono text-[12px] text-fg " +
  "outline-none focus:border-accent";
const HEAD = "text-left text-[11px] font-semibold text-fg-muted";
const ADD = "mt-1 flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay";
const TOOL = "flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-40";

/** What each record type's name and value hold. */
const HINTS: Record<DNSType, { name: string; value: string; what: string }> = {
  A: { name: "www.lab.local", value: "192.168.1.10", what: "IPv4 address" },
  AAAA: { name: "www.lab.local", value: "2001:DB8:1::10", what: "IPv6 address" },
  CNAME: { name: "ftp.lab.local", value: "www.lab.local", what: "Alias of another name" },
  MX: { name: "lab.local", value: "mail.lab.local", what: "Mail server of a domain" },
  NS: { name: "lab.local", value: "ns1.lab.local", what: "DNS server of a domain" },
  PTR: { name: "192.168.1.10", value: "www.lab.local", what: "Reverse lookup: type the address as the name" },
  SRV: { name: "_sip._tcp.lab.local", value: "cucm.lab.local", what: "Host and port of a service" },
  TXT: { name: "lab.local", value: "v=spf1 mx -all", what: "Text" },
};

const SOURCE: Record<string, string> = { records: "Own records", cache: "Cache", forwarder: "Forwarded" };

function number(text: string): number | null {
  const digits = text.replace(/\D/g, "");
  return digits === "" ? null : Number(digits);
}

export function DnsTab({ dns, live, clock, duration, onChange, onClear, onRefresh }: {
  dns: DNSServiceData;
  live: DNSServiceData;
  clock: (seconds: number) => string;
  duration: (seconds: number | null) => string;
  onChange: (patch: Partial<DNSServiceData>) => void;
  onClear: (what: "log" | "cache") => Promise<void>;
  onRefresh: () => void;
}) {
  const ids = useId();
  const setZone = (i: number, zone: string) =>
    onChange({ zones: dns.zones.map((z, k) => (k === i ? zone : z)) });
  const setRecord = (i: number, patch: Partial<DNSRecordData>) =>
    onChange({ records: dns.records.map((r, k) => (k === i ? { ...r, ...patch } : r)) });
  const log = [...(live.log ?? [])].reverse();
  const cache = live.cache ?? [];

  return (
    <>
      <label htmlFor={`${ids}-on`} className="mb-3 flex w-fit cursor-pointer items-center gap-2 font-semibold text-fg">
        <input id={`${ids}-on`} type="checkbox" checked={dns.enabled} className="accent-accent"
          onChange={(e) => onChange({ enabled: e.target.checked })} />
        DNS service on
      </label>
      <p className="mb-3 max-w-3xl text-fg-subtle">
        Devices use this server when its address, IPv4 or IPv6, is their DNS server: on a PC from DHCP, its Edit
        dialog or <code className="font-mono">ipconfig /dns</code>, on a router or switch with{" "}
        <code className="font-mono">ip name-server</code>. Try it with{" "}
        <code className="font-mono">nslookup</code>, <code className="font-mono">nslookup -type=mx</code> or a ping
        by name.
      </p>

      <div className="mb-4 grid gap-4 md:grid-cols-2">
        <section>
          <h3 className="font-semibold text-fg">Zones</h3>
          <p className="mb-1 text-fg-subtle">
            This server has the last word on names in these domains: one that isn&apos;t below doesn&apos;t exist.
          </p>
          {dns.zones.map((zone, i) => (
            <div key={i} className="mt-1 flex max-w-sm items-center gap-1">
              <input aria-label={`Zone ${i + 1}`} className={INPUT} value={zone} placeholder="lab.local"
                onChange={(e) => setZone(i, e.target.value)} />
              <Remove label={`Remove zone ${zone || i + 1}`}
                onClick={() => onChange({ zones: dns.zones.filter((_, k) => k !== i) })} />
            </div>
          ))}
          <button className={ADD} onClick={() => onChange({ zones: [...dns.zones, ""] })}>
            <Plus size={12} aria-hidden="true" /> Add zone
          </button>
        </section>
        <section>
          <h3 className="font-semibold text-fg"><label htmlFor={`${ids}-fw`}>Forwarder</label></h3>
          <p className="mb-2 text-fg-subtle">
            The DNS server asked for every other name, such as another server or the Internet cloud&apos;s{" "}
            <code className="font-mono">8.8.8.8</code>. Empty: those names are not found.
          </p>
          <input id={`${ids}-fw`} className={INPUT + " max-w-sm"} value={dns.forwarder} placeholder="none"
            onChange={(e) => onChange({ forwarder: e.target.value })} />
        </section>
      </div>

      <h3 className="font-semibold text-fg">Records</h3>
      <p className="mb-1 text-fg-subtle">
        A name can have several addresses: they take turns. A name starting with{" "}
        <code className="font-mono">*.</code> answers for every name below it that has no record.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[760px] border-separate border-spacing-x-1 border-spacing-y-1">
          <thead><tr>
            <th className={HEAD}>Name</th><th className={HEAD + " w-24"}>Type</th><th className={HEAD}>Value</th>
            <th className={HEAD + " w-56"}>Priority, weight, port</th><th className={HEAD + " w-24"}>TTL (s)</th>
            <th className="w-8" />
          </tr></thead>
          <tbody>
            {dns.records.map((r, i) => {
              const hint = HINTS[r.type];
              const label = `${r.name || `record ${i + 1}`}`;
              return (
                <tr key={i}>
                  <td><input aria-label={`Name of ${label}`} className={INPUT} value={r.name} placeholder={hint.name}
                    onChange={(e) => setRecord(i, { name: e.target.value })} /></td>
                  <td>
                    <select aria-label={`Type of ${label}`} title={hint.what} className={INPUT} value={r.type}
                      onChange={(e) => setRecord(i, { type: e.target.value as DNSType })}>
                      {DNS_TYPES.map((t) => <option key={t} value={t}>{t}</option>)}
                    </select>
                  </td>
                  <td><input aria-label={`${hint.what} of ${label}`} className={INPUT} value={r.value}
                    placeholder={hint.value} onChange={(e) => setRecord(i, { value: e.target.value })} /></td>
                  <td>
                    <div className="flex gap-1">
                      {(r.type === "MX" || r.type === "SRV") && (
                        <input aria-label={`Priority of ${label}`} title="Priority: the lowest is tried first"
                          className={INPUT} inputMode="numeric" value={r.priority ?? ""} placeholder="10"
                          onChange={(e) => setRecord(i, { priority: number(e.target.value) })} />
                      )}
                      {r.type === "SRV" && (
                        <>
                          <input aria-label={`Weight of ${label}`} title="Weight: the share among equal priorities"
                            className={INPUT} inputMode="numeric" value={r.weight ?? ""} placeholder="0"
                            onChange={(e) => setRecord(i, { weight: number(e.target.value) })} />
                          <input aria-label={`Port of ${label}`} title="Port" className={INPUT} inputMode="numeric"
                            value={r.port ?? ""} placeholder="5060"
                            onChange={(e) => setRecord(i, { port: number(e.target.value) })} />
                        </>
                      )}
                    </div>
                  </td>
                  <td><input aria-label={`TTL of ${label}`} className={INPUT} inputMode="numeric"
                    value={r.ttl ?? ""} placeholder="3600"
                    onChange={(e) => setRecord(i, { ttl: number(e.target.value) })} /></td>
                  <td><Remove label={`Remove ${label}`}
                    onClick={() => onChange({ records: dns.records.filter((_, k) => k !== i) })} /></td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <button className={ADD}
        onClick={() => onChange({ records: [...dns.records, { name: "", type: "A", value: "", ttl: null }] })}>
        <Plus size={12} aria-hidden="true" /> Add record
      </button>

      <div className="mb-1 mt-5 flex flex-wrap items-center gap-2">
        <h3 className="font-semibold text-fg">Query log</h3>
        <span className="text-fg-subtle">{live.queries ?? 0} received</span>
        <div className="ml-auto flex gap-1">
          <button onClick={onRefresh} className={TOOL}><RefreshCw size={12} aria-hidden="true" /> Refresh</button>
          <button onClick={() => void onClear("log")} disabled={log.length === 0} className={TOOL}>
            <Trash2 size={12} aria-hidden="true" /> Clear log
          </button>
        </div>
      </div>
      {log.length === 0 ? (
        <p className="text-fg-subtle">No questions yet.</p>
      ) : (
        <div className="max-h-72 overflow-auto">
          <table className="w-full min-w-[640px] font-mono">
            <thead><tr className="text-left text-fg-muted">
              <th className="pr-4 font-semibold">Time</th><th className="pr-4 font-semibold">From</th>
              <th className="pr-4 font-semibold">Type</th><th className="pr-4 font-semibold">Name</th>
              <th className="pr-4 font-semibold">Answer</th><th className="font-semibold">Source</th>
            </tr></thead>
            <tbody>
              {log.map((e) => (
                <tr key={e.seq} className="align-top">
                  <td className="whitespace-nowrap pr-4 text-fg-muted">{clock(e.time)}</td>
                  <td className="pr-4">{e.client}</td>
                  <td className="pr-4">{e.type}</td>
                  <td className="break-all pr-4">{e.name}</td>
                  <td className={"break-all pr-4 " +
                    (/^(NXDOMAIN|SERVFAIL|no )/.test(e.result) ? "text-danger" : "")}>{e.result}</td>
                  <td className="whitespace-nowrap text-fg-muted">{SOURCE[e.source] ?? ""}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {cache.length > 0 && (
        <>
          <div className="mb-1 mt-5 flex flex-wrap items-center gap-2">
            <h3 className="font-semibold text-fg">Cache</h3>
            <span className="text-fg-subtle">answers kept from other servers until their TTL runs out</span>
            <button onClick={() => void onClear("cache")} className={TOOL + " ml-auto"}>
              <Trash2 size={12} aria-hidden="true" /> Clear cache
            </button>
          </div>
          <div className="overflow-x-auto">
            <table className="font-mono">
              <thead><tr className="text-left text-fg-muted">
                <th className="pr-6 font-semibold">Name</th><th className="pr-6 font-semibold">Type</th>
                <th className="pr-6 font-semibold">Answer</th><th className="font-semibold">Expires in</th>
              </tr></thead>
              <tbody>
                {cache.map((c) => (
                  <tr key={`${c.name} ${c.type}`}>
                    <td className="pr-6">{c.name}</td><td className="pr-6">{c.type}</td>
                    <td className="break-all pr-6">{c.value}</td>
                    <td className="whitespace-nowrap">{c.expires_in < 60 ? `${c.expires_in}s` : duration(c.expires_in)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
    </>
  );
}

function Remove({ label, onClick }: { label: string; onClick: () => void }) {
  return (
    <button aria-label={label} onClick={onClick} className="rounded p-1 text-fg-muted hover:text-danger">
      <Trash2 size={13} aria-hidden="true" />
    </button>
  );
}
