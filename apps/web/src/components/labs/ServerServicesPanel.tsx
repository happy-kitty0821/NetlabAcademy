"use client";

/**
 * ServerServicesPanel — the Server appliance's services: a DHCP server
 * (pools and leases), a DNS server (A records), a syslog server (the
 * messages routers and switches send with "logging host"), an AAA
 * server (TACACS+ and RADIUS for routers and switches with aaa new-model)
 * a file server (TFTP and FTP for "copy ... tftp: / ftp:") and an SNMP
 * manager (polls agents, receives traps and informs).
 *
 * The form is a draft: nothing changes on the server until Save, which
 * sends the whole configuration (the API rejects an invalid field with the
 * reason, shown under the form).  Leases, query counts and syslog messages
 * refresh on their own while the panel is open.
 */

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Eye, Play, Plus, RefreshCw, Save, Trash2, X } from "lucide-react";
import {
  clearServerAaaLog,
  clearServerFileLog,
  clearServerSnmpLog,
  clearServerSyslog,
  deleteServerFile,
  getServerServices,
  readServerFile,
  saveServerServices,
  snmpPoll,
  type AAAServiceData,
  type SnmpCredentials,
  type SnmpPoll,
  type SnmpPollResult,
  type SnmpServiceData,
  type FileServiceData,
  type DHCPPoolData,
  type DNSRecordData,
  type ServerServices,
} from "@/lib/simulation-api";

type Tab = "dhcp" | "dns" | "syslog" | "aaa" | "files" | "snmp";

const REFRESH_MS = 2500;
const INPUT = "w-full min-w-0 rounded border border-line bg-panel px-1.5 py-1 font-mono text-[12px] text-fg " +
  "outline-none focus:border-accent";
const SEVERITY = ["emerg", "alert", "crit", "err", "warning", "notice", "info", "debug"];

/** Lab seconds as the IOS clock prints them (the lab starts on 1 March 1993). */
function labClock(seconds: number): string {
  const d = new Date(Date.UTC(1993, 2, 1) + Math.floor(seconds) * 1000);
  const mon = d.toLocaleString("en-US", { month: "short", timeZone: "UTC" });
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${mon} ${pad(d.getUTCDate())} ${pad(d.getUTCHours())}:${pad(d.getUTCMinutes())}:${pad(d.getUTCSeconds())}`;
}

function duration(seconds: number | null): string {
  if (seconds === null) return "infinite";
  const d = Math.floor(seconds / 86400), h = Math.floor((seconds % 86400) / 3600),
    m = Math.floor((seconds % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}

/** The editable part of the state (what Save sends). */
function draftOf(state: ServerServices): ServerServices {
  return {
    dhcp: {
      enabled: state.dhcp.enabled,
      pools: state.dhcp.pools.map((p) => ({
        name: p.name, network: p.network, mask: p.mask, default_router: p.default_router,
        dns_server: p.dns_server, domain_name: p.domain_name, tftp_server: p.tftp_server ?? "",
        start: p.start, max_users: p.max_users,
      })),
    },
    dns: { enabled: state.dns.enabled, records: state.dns.records.map((r) => ({ ...r })) },
    syslog: { enabled: state.syslog.enabled },
    aaa: {
      tacacs: state.aaa?.tacacs ?? false,
      radius: state.aaa?.radius ?? false,
      clients: (state.aaa?.clients ?? []).map((c) => ({ ...c })),
      users: (state.aaa?.users ?? []).map((u) => ({
        username: u.username, privilege: u.privilege, password: "", password_set: u.password_set,
      })),
    },
    // The settings only: leaving the file list out keeps the files.
    files: {
      tftp: state.files?.tftp ?? false,
      ftp: state.files?.ftp ?? false,
      anonymous: state.files?.anonymous ?? false,
      accounts: (state.files?.accounts ?? []).map((a) => ({
        username: a.username, write: a.write, password: "", password_set: a.password_set,
      })),
    },
    snmp: {
      enabled: state.snmp?.enabled ?? false,
      users: (state.snmp?.users ?? []).map((u) => ({
        name: u.name, auth: u.auth, priv: u.priv, auth_password: "", priv_password: "",
        auth_set: u.auth_set, priv_set: u.priv_set,
      })),
    },
  };
}

const NO_SNMP: SnmpServiceData = { enabled: false, users: [] };

const NO_FILES: FileServiceData = { tftp: false, ftp: false, anonymous: false, accounts: [] };

const NO_AAA: AAAServiceData = { tacacs: false, radius: false, clients: [], users: [] };

const NEW_POOL: DHCPPoolData = {
  name: "", network: "", mask: "255.255.255.0", default_router: "", dns_server: "",
  domain_name: "", tftp_server: "", start: "", max_users: null,
};

export function ServerServicesPanel({ sessionId, deviceId }: { sessionId: string; deviceId: string }) {
  const [tab, setTab] = useState<Tab>("dhcp");
  const [live, setLive] = useState<ServerServices | null>(null);
  const [draft, setDraft] = useState<ServerServices | null>(null);
  const [dirty, setDirty] = useState(false);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const dirtyRef = useRef(false);
  dirtyRef.current = dirty;

  const load = useCallback(async () => {
    try {
      const state = await getServerServices(sessionId, deviceId);
      setLive(state);
      if (!dirtyRef.current) setDraft(draftOf(state));
    } catch {
      /* the lab stopped or the server is busy restarting: try again next tick */
    }
  }, [sessionId, deviceId]);

  useEffect(() => {
    void load();
    const id = window.setInterval(() => void load(), REFRESH_MS);
    return () => window.clearInterval(id);
  }, [load]);

  function edit(update: (d: ServerServices) => ServerServices) {
    setDraft((d) => (d ? update(d) : d));
    setDirty(true);
    setMessage(null);
  }

  async function save() {
    if (!draft) return;
    setSaving(true);
    try {
      const state = await saveServerServices(sessionId, deviceId, draft);
      setLive(state);
      setDraft(draftOf(state));
      setDirty(false);
      setMessage({ ok: true, text: "Saved. The services use the new settings now." });
    } catch (err) {
      const text = (err as { error?: { message?: string } })?.error?.message ?? "Could not save.";
      setMessage({ ok: false, text });
    } finally {
      setSaving(false);
    }
  }

  function discard() {
    if (live) setDraft(draftOf(live));
    setDirty(false);
    setMessage(null);
  }

  if (!draft || !live) {
    return <p className="p-4 text-xs text-fg-subtle">Loading the server&apos;s services…</p>;
  }

  const tabs: { id: Tab; label: string; on: boolean }[] = [
    { id: "dhcp", label: "DHCP", on: draft.dhcp.enabled },
    { id: "dns", label: "DNS", on: draft.dns.enabled },
    { id: "syslog", label: "Syslog", on: draft.syslog.enabled },
    { id: "aaa", label: "AAA", on: !!(draft.aaa?.tacacs || draft.aaa?.radius) },
    { id: "files", label: "Files", on: !!(draft.files?.tftp || draft.files?.ftp) },
    { id: "snmp", label: "SNMP", on: !!draft.snmp?.enabled },
  ];

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface text-xs">
      <div className="flex shrink-0 items-center gap-1 border-b border-line px-2 py-1" role="tablist"
        aria-label="Server services">
        {tabs.map((t) => (
          <button key={t.id} role="tab" aria-selected={tab === t.id} onClick={() => setTab(t.id)}
            className={"flex items-center gap-1.5 rounded px-2.5 py-1 " +
              (tab === t.id ? "bg-panel font-semibold text-accent ring-1 ring-inset ring-line"
                            : "text-fg-muted hover:text-fg")}>
            {t.label}
            <span className={"rounded px-1 text-[10px] font-semibold " +
              (t.on ? "bg-ok/15 text-ok" : "bg-overlay text-fg-subtle")}>{t.on ? "On" : "Off"}</span>
          </button>
        ))}
        <div className="ml-auto flex items-center gap-1.5">
          {dirty && (
            <button onClick={discard} className="rounded px-2 py-1 text-fg-muted hover:text-fg">Discard</button>
          )}
          <button onClick={() => void save()} disabled={!dirty || saving}
            className="flex items-center gap-1 rounded border border-ok bg-ok px-2.5 py-1 font-semibold text-white disabled:opacity-40">
            <Save size={12} aria-hidden="true" /> {saving ? "Saving…" : "Save"}
          </button>
        </div>
      </div>
      {message && (
        <p role={message.ok ? "status" : "alert"}
          className={"shrink-0 border-b border-line px-3 py-1.5 " + (message.ok ? "text-ok" : "text-danger")}>
          {message.text}
        </p>
      )}
      <div className="min-h-0 flex-1 overflow-auto p-3">
        {tab === "dhcp" && <DhcpTab draft={draft} live={live} edit={edit} />}
        {tab === "dns" && <DnsTab draft={draft} live={live} edit={edit} />}
        {tab === "syslog" && (
          <SyslogTab draft={draft} live={live} edit={edit}
            onClear={async () => setLive(await clearServerSyslog(sessionId, deviceId))}
            onRefresh={() => void load()} />
        )}
        {tab === "aaa" && (
          <AaaTab draft={draft} live={live} edit={edit}
            onClear={async () => setLive(await clearServerAaaLog(sessionId, deviceId))}
            onRefresh={() => void load()} />
        )}
        {tab === "files" && (
          <FilesTab draft={draft} live={live} edit={edit}
            onClear={async () => setLive(await clearServerFileLog(sessionId, deviceId))}
            onRefresh={() => void load()}
            onDelete={async (name) => setLive(await deleteServerFile(sessionId, deviceId, name))}
            onRead={async (name) => (await readServerFile(sessionId, deviceId, name)).text} />
        )}
        {tab === "snmp" && (
          <SnmpTab draft={draft} live={live} edit={edit}
            onClear={async () => setLive(await clearServerSnmpLog(sessionId, deviceId))}
            onRefresh={() => void load()}
            onPoll={(target, credentials, poll) => snmpPoll(sessionId, deviceId, target, credentials, poll)} />
        )}
      </div>
    </div>
  );
}

type TabProps = {
  draft: ServerServices;
  live: ServerServices;
  edit: (update: (d: ServerServices) => ServerServices) => void;
};

function ServiceToggle({ label, checked, onChange }: {
  label: string; checked: boolean; onChange: (on: boolean) => void;
}) {
  const id = useId();
  return (
    <label htmlFor={id} className="mb-3 flex w-fit cursor-pointer items-center gap-2 font-semibold text-fg">
      <input id={id} type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)}
        className="accent-accent" />
      {label}
    </label>
  );
}

function DhcpTab({ draft, live, edit }: TabProps) {
  const pools = draft.dhcp.pools;
  const setPool = (i: number, patch: Partial<DHCPPoolData>) =>
    edit((d) => ({ ...d, dhcp: { ...d.dhcp, pools: d.dhcp.pools.map((p, k) => (k === i ? { ...p, ...patch } : p)) } }));
  const leased = new Map((live.dhcp.pools ?? []).map((p) => [p.name, p.leased ?? 0]));
  const cols = ["Pool name", "Network", "Subnet mask", "Default gateway", "DNS server", "Domain name",
    "TFTP server (150)", "Start address", "Max users", "Leased", ""];
  return (
    <>
      <ServiceToggle label="DHCP service on" checked={draft.dhcp.enabled}
        onChange={(on) => edit((d) => ({ ...d, dhcp: { ...d.dhcp, enabled: on } }))} />
      <p className="mb-2 text-fg-subtle">
        Clients on this server&apos;s subnet get an address by broadcast. For other subnets, point
        the router at this server with <code className="font-mono">ip helper-address</code>; the
        pool whose network holds the client&apos;s gateway answers. IP phones find their call
        server through the pool&apos;s TFTP server (DHCP option 150): give it the CUCM&apos;s address.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[960px] border-separate border-spacing-x-1 border-spacing-y-1">
          <thead>
            <tr>{cols.map((c) => <th key={c} className="text-left text-[11px] font-semibold text-fg-muted">{c}</th>)}</tr>
          </thead>
          <tbody>
            {pools.map((p, i) => (
              <tr key={i}>
                <td><input aria-label="Pool name" className={INPUT} value={p.name} placeholder="LAN"
                  onChange={(e) => setPool(i, { name: e.target.value })} /></td>
                <td><input aria-label="Network" className={INPUT} value={p.network} placeholder="192.168.1.0"
                  onChange={(e) => setPool(i, { network: e.target.value })} /></td>
                <td><input aria-label="Subnet mask" className={INPUT} value={p.mask}
                  onChange={(e) => setPool(i, { mask: e.target.value })} /></td>
                <td><input aria-label="Default gateway" className={INPUT} value={p.default_router} placeholder="192.168.1.1"
                  onChange={(e) => setPool(i, { default_router: e.target.value })} /></td>
                <td><input aria-label="DNS server" className={INPUT} value={p.dns_server}
                  onChange={(e) => setPool(i, { dns_server: e.target.value })} /></td>
                <td><input aria-label="Domain name" className={INPUT} value={p.domain_name} placeholder="lab.local"
                  onChange={(e) => setPool(i, { domain_name: e.target.value })} /></td>
                <td><input aria-label="TFTP server (option 150)" className={INPUT} value={p.tftp_server}
                  placeholder="CUCM address"
                  onChange={(e) => setPool(i, { tftp_server: e.target.value })} /></td>
                <td><input aria-label="Start address" className={INPUT} value={p.start} placeholder="first host"
                  onChange={(e) => setPool(i, { start: e.target.value })} /></td>
                <td><input aria-label="Maximum users" className={INPUT} inputMode="numeric"
                  value={p.max_users ?? ""} placeholder="all"
                  onChange={(e) => setPool(i, { max_users: e.target.value === "" ? null : Number(e.target.value) })} /></td>
                <td className="px-1 font-mono text-fg-muted">{leased.get(p.name) ?? 0}</td>
                <td>
                  <button aria-label={`Remove pool ${p.name || i + 1}`} className="rounded p-1 text-fg-muted hover:text-danger"
                    onClick={() => edit((d) => ({ ...d, dhcp: { ...d.dhcp, pools: d.dhcp.pools.filter((_, k) => k !== i) } }))}>
                    <Trash2 size={13} aria-hidden="true" />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <button className="mt-1 flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay"
        onClick={() => edit((d) => ({ ...d, dhcp: { ...d.dhcp, pools: [...d.dhcp.pools, { ...NEW_POOL }] } }))}>
        <Plus size={12} aria-hidden="true" /> Add pool
      </button>

      <h3 className="mb-1 mt-4 font-semibold text-fg">Leases</h3>
      {(live.dhcp.bindings ?? []).length === 0 ? (
        <p className="text-fg-subtle">No leases yet. On a PC, run <code className="font-mono">ipconfig /renew</code>.</p>
      ) : (
        <table className="font-mono">
          <thead><tr className="text-left text-fg-muted">
            <th className="pr-6 font-semibold">IP address</th><th className="pr-6 font-semibold">Client MAC</th>
            <th className="pr-6 font-semibold">Pool</th><th className="font-semibold">Expires in</th>
          </tr></thead>
          <tbody>
            {(live.dhcp.bindings ?? []).map((b) => (
              <tr key={b.ip}><td className="pr-6">{b.ip}</td><td className="pr-6">{b.mac}</td>
                <td className="pr-6">{b.pool}</td><td>{duration(b.expires_in)}</td></tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

function DnsTab({ draft, live, edit }: TabProps) {
  const records = draft.dns.records;
  const setRecord = (i: number, patch: Partial<DNSRecordData>) =>
    edit((d) => ({ ...d, dns: { ...d.dns, records: d.dns.records.map((r, k) => (k === i ? { ...r, ...patch } : r)) } }));
  return (
    <>
      <ServiceToggle label="DNS service on" checked={draft.dns.enabled}
        onChange={(on) => edit((d) => ({ ...d, dns: { ...d.dns, enabled: on } }))} />
      <p className="mb-2 text-fg-subtle">
        A records: a PC that uses this server (from DHCP, its Edit dialog or{" "}
        <code className="font-mono">ipconfig /dns</code>) can run{" "}
        <code className="font-mono">nslookup</code> and <code className="font-mono">ping</code> by name.
        {typeof live.dns.queries === "number" && ` ${live.dns.queries} queries answered.`}
      </p>
      <table className="w-full max-w-xl border-separate border-spacing-x-1 border-spacing-y-1">
        <thead><tr>
          <th className="text-left text-[11px] font-semibold text-fg-muted">Name</th>
          <th className="text-left text-[11px] font-semibold text-fg-muted">Address</th><th />
        </tr></thead>
        <tbody>
          {records.map((r, i) => (
            <tr key={i}>
              <td><input aria-label="Host name" className={INPUT} value={r.name} placeholder="www.lab.local"
                onChange={(e) => setRecord(i, { name: e.target.value })} /></td>
              <td><input aria-label="Address" className={INPUT} value={r.address} placeholder="192.168.1.10"
                onChange={(e) => setRecord(i, { address: e.target.value })} /></td>
              <td className="w-8">
                <button aria-label={`Remove record ${r.name || i + 1}`} className="rounded p-1 text-fg-muted hover:text-danger"
                  onClick={() => edit((d) => ({ ...d, dns: { ...d.dns, records: d.dns.records.filter((_, k) => k !== i) } }))}>
                  <Trash2 size={13} aria-hidden="true" />
                </button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button className="mt-1 flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay"
        onClick={() => edit((d) => ({ ...d, dns: { ...d.dns, records: [...d.dns.records, { name: "", address: "" }] } }))}>
        <Plus size={12} aria-hidden="true" /> Add record
      </button>
    </>
  );
}

function SyslogTab({ draft, live, edit, onClear, onRefresh }: TabProps & {
  onClear: () => Promise<void>; onRefresh: () => void;
}) {
  const entries = live.syslog.entries ?? [];
  const endRef = useRef<HTMLTableRowElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "nearest" }); }, [entries.length]);
  return (
    <>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <ServiceToggle label="Syslog service on" checked={draft.syslog.enabled}
          onChange={(on) => edit((d) => ({ ...d, syslog: { enabled: on } }))} />
        <div className="mb-3 ml-auto flex gap-1">
          <button onClick={onRefresh} className="flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:bg-overlay hover:text-fg">
            <RefreshCw size={12} aria-hidden="true" /> Refresh
          </button>
          <button onClick={() => void onClear()} disabled={entries.length === 0}
            className="flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:bg-overlay hover:text-danger disabled:opacity-40">
            <Trash2 size={12} aria-hidden="true" /> Clear
          </button>
        </div>
      </div>
      {entries.length === 0 ? (
        <p className="text-fg-subtle">
          No messages yet. On a router or switch: <code className="font-mono">logging host &lt;this server&apos;s address&gt;</code>
          {" "}(a switch also needs a management interface and <code className="font-mono">ip default-gateway</code>).
        </p>
      ) : (
        <table className="w-full font-mono">
          <thead><tr className="text-left text-fg-muted">
            <th className="pr-4 font-semibold">Time</th><th className="pr-4 font-semibold">From</th>
            <th className="pr-4 font-semibold">Device</th><th className="pr-4 font-semibold">Level</th>
            <th className="font-semibold">Message</th>
          </tr></thead>
          <tbody>
            {entries.map((e, i) => (
              <tr key={e.seq} ref={i === entries.length - 1 ? endRef : undefined} className="align-top">
                <td className="whitespace-nowrap pr-4 text-fg-muted">{labClock(e.received)}</td>
                <td className="pr-4">{e.source}</td>
                <td className="pr-4">{e.hostname}</td>
                <td className={"pr-4 " + (e.severity <= 3 ? "text-danger" : e.severity === 4 ? "text-warn" : "text-fg-muted")}>
                  {SEVERITY[e.severity] ?? e.severity}
                </td>
                <td className="break-all">{e.text}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </>
  );
}

const RESULT_TEXT: Record<string, string> = {
  pass: "Accepted", fail: "Rejected", error: "Error", dropped: "Dropped", record: "Recorded",
};
const KIND_TEXT: Record<string, string> = {
  authen: "Authentication", author: "Authorization", acct: "Accounting",
};

function AaaTab({ draft, live, edit, onClear, onRefresh }: TabProps & {
  onClear: () => Promise<void>; onRefresh: () => void;
}) {
  const aaa = draft.aaa ?? NO_AAA;
  const setAaa = (patch: Partial<AAAServiceData>) => edit((d) => ({ ...d, aaa: { ...(d.aaa ?? NO_AAA), ...patch } }));
  const entries = live.aaa?.log ?? [];
  const endRef = useRef<HTMLTableRowElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "nearest" }); }, [entries.length]);
  const head = "text-left text-[11px] font-semibold text-fg-muted";
  return (
    <>
      <div className="flex flex-wrap gap-x-6">
        <ServiceToggle label="TACACS+ (TCP 49)" checked={aaa.tacacs} onChange={(on) => setAaa({ tacacs: on })} />
        <ServiceToggle label="RADIUS (UDP 1812 / 1813)" checked={aaa.radius} onChange={(on) => setAaa({ radius: on })} />
      </div>
      <p className="mb-2 text-fg-subtle">
        Routers and switches with <code className="font-mono">aaa new-model</code> ask this server to check
        logins (<code className="font-mono">tacacs server</code> / <code className="font-mono">radius server</code>{" "}
        with this server&apos;s address and the same key). Only the clients listed here get an answer.
      </p>

      <div className="grid gap-4 lg:grid-cols-2">
        <section>
          <h3 className="mb-1 font-semibold text-fg">Clients (network devices)</h3>
          <table className="w-full border-separate border-spacing-x-1 border-spacing-y-1">
            <thead><tr><th className={head}>Address</th><th className={head}>Shared key</th><th /></tr></thead>
            <tbody>
              {aaa.clients.map((c, i) => (
                <tr key={i}>
                  <td><input aria-label="Client address" className={INPUT} value={c.address} placeholder="192.168.1.1"
                    onChange={(e) => setAaa({ clients: aaa.clients.map((x, k) => (k === i ? { ...x, address: e.target.value } : x)) })} /></td>
                  <td><input aria-label="Shared key" className={INPUT} value={c.key} autoComplete="off"
                    onChange={(e) => setAaa({ clients: aaa.clients.map((x, k) => (k === i ? { ...x, key: e.target.value } : x)) })} /></td>
                  <td className="w-8">
                    <button aria-label={`Remove client ${c.address || i + 1}`} className="rounded p-1 text-fg-muted hover:text-danger"
                      onClick={() => setAaa({ clients: aaa.clients.filter((_, k) => k !== i) })}>
                      <Trash2 size={13} aria-hidden="true" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <button className="mt-1 flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay"
            onClick={() => setAaa({ clients: [...aaa.clients, { address: "", key: "" }] })}>
            <Plus size={12} aria-hidden="true" /> Add client
          </button>
        </section>

        <section>
          <h3 className="mb-1 font-semibold text-fg">Users</h3>
          <table className="w-full border-separate border-spacing-x-1 border-spacing-y-1">
            <thead><tr><th className={head}>Username</th><th className={head}>Password</th>
              <th className={head}>Privilege</th><th /></tr></thead>
            <tbody>
              {aaa.users.map((u, i) => (
                <tr key={i}>
                  <td><input aria-label="Username" className={INPUT} value={u.username} autoComplete="off"
                    onChange={(e) => setAaa({ users: aaa.users.map((x, k) => (k === i ? { ...x, username: e.target.value } : x)) })} /></td>
                  <td><input aria-label="Password" type="password" className={INPUT} value={u.password ?? ""}
                    autoComplete="new-password" placeholder={u.password_set ? "unchanged" : "password"}
                    onChange={(e) => setAaa({ users: aaa.users.map((x, k) => (k === i ? { ...x, password: e.target.value } : x)) })} /></td>
                  <td className="w-20"><input aria-label="Privilege level" className={INPUT} inputMode="numeric" value={u.privilege}
                    onChange={(e) => setAaa({ users: aaa.users.map((x, k) => (k === i ? { ...x, privilege: Number(e.target.value) || 0 } : x)) })} /></td>
                  <td className="w-8">
                    <button aria-label={`Remove user ${u.username || i + 1}`} className="rounded p-1 text-fg-muted hover:text-danger"
                      onClick={() => setAaa({ users: aaa.users.filter((_, k) => k !== i) })}>
                      <Trash2 size={13} aria-hidden="true" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <button className="mt-1 flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay"
            onClick={() => setAaa({ users: [...aaa.users, { username: "", privilege: 1, password: "" }] })}>
            <Plus size={12} aria-hidden="true" /> Add user
          </button>
          <p className="mt-1 text-fg-subtle">
            The privilege level is sent with exec authorization
            (<code className="font-mono">aaa authorization exec</code>); without it a login lands at level 1.
          </p>
        </section>
      </div>

      <div className="mb-1 mt-4 flex flex-wrap items-center gap-3">
        <h3 className="font-semibold text-fg">Log</h3>
        <div className="ml-auto flex gap-1">
          <button onClick={onRefresh} className="flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:bg-overlay hover:text-fg">
            <RefreshCw size={12} aria-hidden="true" /> Refresh
          </button>
          <button onClick={() => void onClear()} disabled={entries.length === 0}
            className="flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:bg-overlay hover:text-danger disabled:opacity-40">
            <Trash2 size={12} aria-hidden="true" /> Clear
          </button>
        </div>
      </div>
      {entries.length === 0 ? (
        <p className="text-fg-subtle">No requests yet. Log in to a router that uses this server.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] font-mono">
            <thead><tr className="text-left text-fg-muted">
              <th className="pr-4 font-semibold">Time</th><th className="pr-4 font-semibold">Protocol</th>
              <th className="pr-4 font-semibold">Client</th><th className="pr-4 font-semibold">User</th>
              <th className="pr-4 font-semibold">Request</th><th className="pr-4 font-semibold">Result</th>
              <th className="font-semibold">Detail</th>
            </tr></thead>
            <tbody>
              {entries.map((e, i) => (
                <tr key={e.seq} ref={i === entries.length - 1 ? endRef : undefined} className="align-top">
                  <td className="whitespace-nowrap pr-4 text-fg-muted">{labClock(e.received)}</td>
                  <td className="pr-4">{e.protocol === "tacacs" ? "TACACS+" : "RADIUS"}</td>
                  <td className="pr-4">{e.client}</td>
                  <td className="pr-4">{e.username || "-"}</td>
                  <td className="pr-4">{KIND_TEXT[e.kind] ?? e.kind}</td>
                  <td className={"pr-4 " + (e.result === "pass" ? "text-ok"
                    : e.result === "record" ? "text-fg-muted" : "text-danger")}>{RESULT_TEXT[e.result] ?? e.result}</td>
                  <td className="break-all">{e.detail}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function bytes(n: number): string {
  if (n < 10_000) return `${n} B`;
  if (n < 10_000_000) return `${Math.round(n / 1024)} KB`;
  return `${(n / 1_048_576).toFixed(1)} MB`;
}

function FilesTab({ draft, live, edit, onClear, onRefresh, onDelete, onRead }: TabProps & {
  onClear: () => Promise<void>;
  onRefresh: () => void;
  onDelete: (name: string) => Promise<void>;
  onRead: (name: string) => Promise<string>;
}) {
  const files = draft.files ?? NO_FILES;
  const setFiles = (patch: Partial<FileServiceData>) =>
    edit((d) => ({ ...d, files: { ...(d.files ?? NO_FILES), ...patch } }));
  const stored = live.files?.files ?? [];
  const received = stored.filter((f) => !f.readonly);
  const images = stored.filter((f) => f.readonly);
  const entries = live.files?.log ?? [];
  const [viewing, setViewing] = useState<{ name: string; text: string } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const endRef = useRef<HTMLTableRowElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "nearest" }); }, [entries.length]);
  const head = "text-left text-[11px] font-semibold text-fg-muted";

  async function view(name: string) {
    setError(null);
    try {
      setViewing({ name, text: await onRead(name) });
    } catch (err) {
      setError((err as { error?: { message?: string } })?.error?.message ?? "Could not open the file.");
    }
  }

  async function remove(name: string) {
    setError(null);
    try {
      await onDelete(name);
      if (viewing?.name === name) setViewing(null);
    } catch (err) {
      setError((err as { error?: { message?: string } })?.error?.message ?? "Could not delete the file.");
    }
  }

  return (
    <>
      <div className="flex flex-wrap gap-x-6">
        <ServiceToggle label="TFTP (UDP 69)" checked={files.tftp} onChange={(on) => setFiles({ tftp: on })} />
        <ServiceToggle label="FTP (TCP 21, passive)" checked={files.ftp} onChange={(on) => setFiles({ ftp: on })} />
        <ServiceToggle label="Anonymous FTP (read only)" checked={files.anonymous}
          onChange={(on) => setFiles({ anonymous: on })} />
      </div>
      <p className="mb-2 text-fg-subtle">
        Routers and switches back up and restore their configuration with{" "}
        <code className="font-mono">copy running-config tftp:</code> or{" "}
        <code className="font-mono">copy ftp: running-config</code>. TFTP has no login; FTP checks the
        accounts below (<code className="font-mono">ip ftp username</code> /{" "}
        <code className="font-mono">ip ftp password</code> on the device, or{" "}
        <code className="font-mono">ftp://user:password@host/file</code>).
      </p>

      <div className="grid gap-4 lg:grid-cols-2">
        <section>
          <h3 className="mb-1 font-semibold text-fg">FTP accounts</h3>
          <table className="w-full border-separate border-spacing-x-1 border-spacing-y-1">
            <thead><tr><th className={head}>Username</th><th className={head}>Password</th>
              <th className={head}>Can upload</th><th /></tr></thead>
            <tbody>
              {files.accounts.map((a, i) => (
                <tr key={i}>
                  <td><input aria-label="FTP username" className={INPUT} value={a.username} autoComplete="off"
                    onChange={(e) => setFiles({ accounts: files.accounts.map((x, k) => (k === i ? { ...x, username: e.target.value } : x)) })} /></td>
                  <td><input aria-label="FTP password" type="password" className={INPUT} value={a.password ?? ""}
                    autoComplete="new-password" placeholder={a.password_set ? "unchanged" : "password"}
                    onChange={(e) => setFiles({ accounts: files.accounts.map((x, k) => (k === i ? { ...x, password: e.target.value } : x)) })} /></td>
                  <td className="w-24 text-center">
                    <input type="checkbox" aria-label={`${a.username || "Account"} can upload`} checked={a.write}
                      className="accent-accent"
                      onChange={(e) => setFiles({ accounts: files.accounts.map((x, k) => (k === i ? { ...x, write: e.target.checked } : x)) })} />
                  </td>
                  <td className="w-8">
                    <button aria-label={`Remove account ${a.username || i + 1}`} className="rounded p-1 text-fg-muted hover:text-danger"
                      onClick={() => setFiles({ accounts: files.accounts.filter((_, k) => k !== i) })}>
                      <Trash2 size={13} aria-hidden="true" />
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          <button className="mt-1 flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay"
            onClick={() => setFiles({ accounts: [...files.accounts, { username: "", write: true, password: "" }] })}>
            <Plus size={12} aria-hidden="true" /> Add account
          </button>
        </section>

        <section>
          <h3 className="mb-1 font-semibold text-fg">Files received</h3>
          {received.length === 0 ? (
            <p className="text-fg-subtle">None yet. Copy a configuration to this server from a router or switch.</p>
          ) : (
            <table className="w-full font-mono">
              <thead><tr>
                <th className={head}>Name</th><th className={head}>Size</th><th className={head}>From</th>
                <th className={head}>Time</th><th />
              </tr></thead>
              <tbody>
                {received.map((f) => (
                  <tr key={f.name} className="align-top">
                    <td className="break-all pr-3">{f.name}</td>
                    <td className="whitespace-nowrap pr-3">{bytes(f.size)}</td>
                    <td className="pr-3">{f.source || "-"}</td>
                    <td className="whitespace-nowrap pr-3 text-fg-muted">{f.received === null ? "-" : labClock(f.received)}</td>
                    <td className="whitespace-nowrap">
                      {f.kind === "config" && (
                        <button aria-label={`View ${f.name}`} onClick={() => void view(f.name)}
                          className="rounded p-1 text-fg-muted hover:text-accent">
                          <Eye size={13} aria-hidden="true" />
                        </button>
                      )}
                      <button aria-label={`Delete ${f.name}`} onClick={() => void remove(f.name)}
                        className="rounded p-1 text-fg-muted hover:text-danger">
                        <Trash2 size={13} aria-hidden="true" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {images.length > 0 && (
            <details className="mt-2">
              <summary className="cursor-pointer text-fg-muted">IOS images ({images.length}, read only)</summary>
              <ul className="mt-1 font-mono text-fg-muted">
                {images.map((f) => <li key={f.name} className="break-all">{f.name} <span className="text-fg-subtle">{bytes(f.size)}</span></li>)}
              </ul>
            </details>
          )}
          {error && <p role="alert" className="mt-1 text-danger">{error}</p>}
        </section>
      </div>

      {viewing && (
        <section className="mt-3 rounded border border-line bg-panel">
          <div className="flex items-center border-b border-line px-2 py-1">
            <h3 className="font-mono font-semibold text-fg">{viewing.name}</h3>
            <button aria-label="Close the file" onClick={() => setViewing(null)}
              className="ml-auto rounded p-1 text-fg-muted hover:text-fg">
              <X size={13} aria-hidden="true" />
            </button>
          </div>
          <pre className="max-h-64 overflow-auto whitespace-pre p-2 font-mono text-[11px] text-fg">{viewing.text}</pre>
        </section>
      )}

      <div className="mb-1 mt-4 flex flex-wrap items-center gap-3">
        <h3 className="font-semibold text-fg">Transfers</h3>
        <div className="ml-auto flex gap-1">
          <button onClick={onRefresh} className="flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:bg-overlay hover:text-fg">
            <RefreshCw size={12} aria-hidden="true" /> Refresh
          </button>
          <button onClick={() => void onClear()} disabled={entries.length === 0}
            className="flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:bg-overlay hover:text-danger disabled:opacity-40">
            <Trash2 size={12} aria-hidden="true" /> Clear
          </button>
        </div>
      </div>
      {entries.length === 0 ? (
        <p className="text-fg-subtle">No transfers yet.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] font-mono">
            <thead><tr className="text-left text-fg-muted">
              <th className="pr-4 font-semibold">Time</th><th className="pr-4 font-semibold">Protocol</th>
              <th className="pr-4 font-semibold">Client</th><th className="pr-4 font-semibold">User</th>
              <th className="pr-4 font-semibold">File</th><th className="pr-4 font-semibold">Direction</th>
              <th className="pr-4 font-semibold">Size</th><th className="font-semibold">Result</th>
            </tr></thead>
            <tbody>
              {entries.map((e, i) => (
                <tr key={e.seq} ref={i === entries.length - 1 ? endRef : undefined} className="align-top">
                  <td className="whitespace-nowrap pr-4 text-fg-muted">{labClock(e.received)}</td>
                  <td className="pr-4">{e.protocol.toUpperCase()}</td>
                  <td className="pr-4">{e.client}</td>
                  <td className="pr-4">{e.username || "-"}</td>
                  <td className="break-all pr-4">{e.filename}</td>
                  <td className="pr-4">{e.direction === "upload" ? "to server" : "from server"}</td>
                  <td className="whitespace-nowrap pr-4">{e.size ? bytes(e.size) : "-"}</td>
                  <td className={e.result === "ok" ? "text-ok" : "text-danger"}>{e.result}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

const SYSTEM_OBJECTS = ["sysName", "sysLocation", "sysContact"] as const;

type PollForm = {
  target: string;
  version: "1" | "2c" | "3";
  community: string;
  user: string;
  level: "noauth" | "auth" | "priv";
  auth: "md5" | "sha";
  auth_password: string;
  priv: "des" | "3des" | "aes128" | "aes192" | "aes256";
  priv_password: string;
  op: "system" | "interfaces" | "walk" | "set";
  subtree: string;
  object: (typeof SYSTEM_OBJECTS)[number];
  value: string;
};

function SnmpTab({ draft, live, edit, onClear, onRefresh, onPoll }: TabProps & {
  onClear: () => Promise<void>;
  onRefresh: () => void;
  onPoll: (target: string, credentials: SnmpCredentials, poll: SnmpPoll) => Promise<SnmpPollResult>;
}) {
  const snmp = draft.snmp ?? NO_SNMP;
  const setSnmp = (patch: Partial<SnmpServiceData>) => edit((d) => ({ ...d, snmp: { ...(d.snmp ?? NO_SNMP), ...patch } }));
  const entries = live.snmp?.log ?? [];
  const endRef = useRef<HTMLTableRowElement>(null);
  useEffect(() => { endRef.current?.scrollIntoView({ block: "nearest" }); }, [entries.length]);
  const head = "text-left text-[11px] font-semibold text-fg-muted";
  const [form, setForm] = useState<PollForm>({
    target: "", version: "2c", community: "", user: "", level: "noauth", auth: "sha", auth_password: "",
    priv: "aes128", priv_password: "", op: "system", subtree: "ifTable", object: "sysLocation", value: "",
  });
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<SnmpPollResult | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);
  const setF = <K extends keyof PollForm>(key: K, value: PollForm[K]) => setForm((f) => ({ ...f, [key]: value }));

  async function poll() {
    const credentials: SnmpCredentials = form.version === "3"
      ? {
        version: "3", user: form.user.trim(), level: form.level,
        ...(form.level !== "noauth" ? { auth: form.auth, auth_password: form.auth_password } : {}),
        ...(form.level === "priv" ? { priv: form.priv, priv_password: form.priv_password } : {}),
      }
      : { version: form.version, community: form.community };
    const request: SnmpPoll = form.op === "system" ? { action: "snmp_get" }
      : form.op === "interfaces" ? { action: "snmp_walk", subtree: "ifTable" }
      : form.op === "walk" ? { action: "snmp_walk", subtree: form.subtree.trim() || "system" }
      : { action: "snmp_set", oid: `${form.object}.0`, value: form.value };
    setBusy(true);
    setPollError(null);
    try {
      setResult(await onPoll(form.target.trim(), credentials, request));
    } catch (err) {
      setResult(null);
      setPollError((err as { error?: { message?: string } })?.error?.message ?? "Could not poll the agent.");
    } finally {
      setBusy(false);
    }
  }

  const select = INPUT + " font-sans";
  return (
    <>
      <ServiceToggle label="Trap receiver (UDP 162)" checked={snmp.enabled} onChange={(on) => setSnmp({ enabled: on })} />
      <p className="mb-2 text-fg-subtle">
        This server is the SNMP manager. Poll a router or switch that has{" "}
        <code className="font-mono">snmp-server community</code> or an SNMPv3{" "}
        <code className="font-mono">snmp-server user</code>; with the receiver on, it logs the traps and informs
        sent with <code className="font-mono">snmp-server host</code> to this address.
      </p>

      <section className="mb-4 rounded border border-line p-2">
        <h3 className="mb-2 font-semibold text-fg">Poll an agent</h3>
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <label className="grid gap-0.5"><span className={head}>Agent address</span>
            <input className={INPUT} value={form.target} placeholder="192.168.1.1"
              onChange={(e) => setF("target", e.target.value)} /></label>
          <label className="grid gap-0.5"><span className={head}>Version</span>
            <select className={select} value={form.version} onChange={(e) => setF("version", e.target.value as PollForm["version"])}>
              <option value="1">SNMPv1</option><option value="2c">SNMPv2c</option><option value="3">SNMPv3</option>
            </select></label>
          {form.version !== "3" ? (
            <label className="grid gap-0.5"><span className={head}>Community</span>
              <input className={INPUT} type="password" autoComplete="off" value={form.community}
                onChange={(e) => setF("community", e.target.value)} /></label>
          ) : (
            <>
              <label className="grid gap-0.5"><span className={head}>User</span>
                <input className={INPUT} autoComplete="off" value={form.user}
                  onChange={(e) => setF("user", e.target.value)} /></label>
              <label className="grid gap-0.5"><span className={head}>Security level</span>
                <select className={select} value={form.level} onChange={(e) => setF("level", e.target.value as PollForm["level"])}>
                  <option value="noauth">noAuthNoPriv</option><option value="auth">authNoPriv</option>
                  <option value="priv">authPriv</option>
                </select></label>
              {form.level !== "noauth" && (
                <label className="grid gap-0.5"><span className={head}>Authentication</span>
                  <div className="flex gap-1">
                    <select className={select + " w-20"} aria-label="Authentication protocol" value={form.auth}
                      onChange={(e) => setF("auth", e.target.value as PollForm["auth"])}>
                      <option value="sha">SHA</option><option value="md5">MD5</option>
                    </select>
                    <input className={INPUT} type="password" aria-label="Authentication password" autoComplete="new-password"
                      value={form.auth_password} onChange={(e) => setF("auth_password", e.target.value)} />
                  </div></label>
              )}
              {form.level === "priv" && (
                <label className="grid gap-0.5"><span className={head}>Privacy</span>
                  <div className="flex gap-1">
                    <select className={select + " w-24"} aria-label="Privacy protocol" value={form.priv}
                      onChange={(e) => setF("priv", e.target.value as PollForm["priv"])}>
                      <option value="aes128">AES 128</option><option value="aes192">AES 192</option>
                      <option value="aes256">AES 256</option><option value="3des">3DES</option><option value="des">DES</option>
                    </select>
                    <input className={INPUT} type="password" aria-label="Privacy password" autoComplete="new-password"
                      value={form.priv_password} onChange={(e) => setF("priv_password", e.target.value)} />
                  </div></label>
              )}
            </>
          )}
        </div>
        <div className="mt-2 flex flex-wrap items-end gap-2">
          <label className="grid gap-0.5"><span className={head}>Operation</span>
            <select className={select} value={form.op} onChange={(e) => setF("op", e.target.value as PollForm["op"])}>
              <option value="system">Get the system group</option>
              <option value="interfaces">Walk the interface table</option>
              <option value="walk">Walk a subtree</option>
              <option value="set">Set an object</option>
            </select></label>
          {form.op === "walk" && (
            <label className="grid gap-0.5"><span className={head}>Subtree</span>
              <input className={INPUT} value={form.subtree} placeholder="system, ifTable or an OID"
                onChange={(e) => setF("subtree", e.target.value)} /></label>
          )}
          {form.op === "set" && (
            <>
              <label className="grid gap-0.5"><span className={head}>Object</span>
                <select className={select} value={form.object} onChange={(e) => setF("object", e.target.value as PollForm["object"])}>
                  {SYSTEM_OBJECTS.map((o) => <option key={o} value={o}>{o}</option>)}
                </select></label>
              <label className="grid gap-0.5"><span className={head}>Value</span>
                <input className={INPUT} value={form.value} onChange={(e) => setF("value", e.target.value)} /></label>
            </>
          )}
          <button onClick={() => void poll()} disabled={busy || !form.target.trim()}
            className="flex items-center gap-1 rounded border border-accent px-2.5 py-1 font-semibold text-accent hover:bg-overlay disabled:opacity-40">
            <Play size={12} aria-hidden="true" /> {busy ? "Polling…" : "Send"}
          </button>
        </div>
        {pollError && <p role="alert" className="mt-2 text-danger">{pollError}</p>}
        {result && (
          <div className="mt-2">
            {result.error && <p role="status" className="mb-1 text-danger">{result.error}</p>}
            {result.varbinds.length > 0 && (
              <div className="max-h-64 overflow-auto">
                <table className="w-full font-mono">
                  <thead><tr><th className={head}>Object</th><th className={head}>Type</th><th className={head}>Value</th></tr></thead>
                  <tbody>
                    {result.varbinds.map((v) => (
                      <tr key={v.oid} className="align-top">
                        <td className="pr-3" title={v.oid}>{v.name}</td>
                        <td className="whitespace-nowrap pr-3 text-fg-muted">{v.type}</td>
                        <td className="break-all">{v.value}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {result.ok && result.varbinds.length === 0 && <p className="text-fg-subtle">No objects in that subtree.</p>}
          </div>
        )}
      </section>

      <section className="mb-4">
        <h3 className="mb-1 font-semibold text-fg">SNMPv3 users for traps and informs</h3>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[640px] border-separate border-spacing-x-1 border-spacing-y-1">
            <thead><tr><th className={head}>User</th><th className={head}>Authentication</th><th className={head}>Password</th>
              <th className={head}>Privacy</th><th className={head}>Password</th><th /></tr></thead>
            <tbody>
              {snmp.users.map((u, i) => {
                const setUser = (patch: Partial<typeof u>) =>
                  setSnmp({ users: snmp.users.map((x, k) => (k === i ? { ...x, ...patch } : x)) });
                return (
                  <tr key={i}>
                    <td><input aria-label="v3 user name" className={INPUT} value={u.name} autoComplete="off"
                      onChange={(e) => setUser({ name: e.target.value })} /></td>
                    <td className="w-24"><select aria-label="Authentication protocol" className={select} value={u.auth}
                      onChange={(e) => setUser({ auth: e.target.value as typeof u.auth, ...(e.target.value ? {} : { priv: "" as const }) })}>
                      <option value="">None</option><option value="sha">SHA</option><option value="md5">MD5</option>
                    </select></td>
                    <td><input aria-label="Authentication password" type="password" className={INPUT} disabled={!u.auth}
                      value={u.auth_password ?? ""} autoComplete="new-password"
                      placeholder={u.auth_set ? "unchanged" : u.auth ? "password" : ""}
                      onChange={(e) => setUser({ auth_password: e.target.value })} /></td>
                    <td className="w-28"><select aria-label="Privacy protocol" className={select} value={u.priv} disabled={!u.auth}
                      onChange={(e) => setUser({ priv: e.target.value as typeof u.priv })}>
                      <option value="">None</option><option value="aes128">AES 128</option><option value="aes192">AES 192</option>
                      <option value="aes256">AES 256</option><option value="3des">3DES</option><option value="des">DES</option>
                    </select></td>
                    <td><input aria-label="Privacy password" type="password" className={INPUT} disabled={!u.priv}
                      value={u.priv_password ?? ""} autoComplete="new-password"
                      placeholder={u.priv_set ? "unchanged" : u.priv ? "password" : ""}
                      onChange={(e) => setUser({ priv_password: e.target.value })} /></td>
                    <td className="w-8">
                      <button aria-label={`Remove user ${u.name || i + 1}`} className="rounded p-1 text-fg-muted hover:text-danger"
                        onClick={() => setSnmp({ users: snmp.users.filter((_, k) => k !== i) })}>
                        <Trash2 size={13} aria-hidden="true" />
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <button className="mt-1 flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay"
          onClick={() => setSnmp({ users: [...snmp.users, { name: "", auth: "sha", priv: "", auth_password: "", priv_password: "" }] })}>
          <Plus size={12} aria-hidden="true" /> Add user
        </button>
        <p className="mt-1 text-fg-subtle">
          The same user, protocols and passwords as <code className="font-mono">snmp-server user</code> on the device
          that sends with <code className="font-mono">snmp-server host ... version 3</code>. v1 and v2c notifications
          are accepted with any community.
        </p>
      </section>

      <div className="mb-1 flex flex-wrap items-center gap-3">
        <h3 className="font-semibold text-fg">Traps and informs received</h3>
        <div className="ml-auto flex gap-1">
          <button onClick={onRefresh} className="flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:bg-overlay hover:text-fg">
            <RefreshCw size={12} aria-hidden="true" /> Refresh
          </button>
          <button onClick={() => void onClear()} disabled={entries.length === 0}
            className="flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:bg-overlay hover:text-danger disabled:opacity-40">
            <Trash2 size={12} aria-hidden="true" /> Clear
          </button>
        </div>
      </div>
      {entries.length === 0 ? (
        <p className="text-fg-subtle">None yet. Turn on the receiver and point a device at this server.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] font-mono">
            <thead><tr className="text-left text-fg-muted">
              <th className="pr-4 font-semibold">Time</th><th className="pr-4 font-semibold">From</th>
              <th className="pr-4 font-semibold">Version</th><th className="pr-4 font-semibold">Notification</th>
              <th className="pr-4 font-semibold">Objects</th><th className="font-semibold">Result</th>
            </tr></thead>
            <tbody>
              {entries.map((e, i) => (
                <tr key={e.seq} ref={i === entries.length - 1 ? endRef : undefined} className="align-top">
                  <td className="whitespace-nowrap pr-4 text-fg-muted">{labClock(e.received)}</td>
                  <td className="pr-4">{e.source}</td>
                  <td className="whitespace-nowrap pr-4">v{e.version} {e.kind}</td>
                  <td className="pr-4">{e.trap || "-"}</td>
                  <td className="break-all pr-4">{e.varbinds.map(([n, , v]) => `${n}=${v}`).join(", ") || "-"}</td>
                  <td className={e.result === "ok" ? "text-ok" : "text-danger"}>{e.result}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
