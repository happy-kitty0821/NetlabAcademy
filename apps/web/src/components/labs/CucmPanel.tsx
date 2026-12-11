"use client";

/**
 * CucmPanel — CUCM Administration for the Cisco Unified CM appliance:
 *
 *   System             the server's address, phones registered, calls up now
 *                      and auto-registration (an unknown phone takes the next
 *                      free number in the range).
 *   Phones             the phones in the database: MAC (SEP…), description,
 *                      line, and whether each is registered.  Reset sends a
 *                      phone its new configuration.
 *   Directory Numbers  the extensions, with the name the other phone shows.
 *   SIP Trunks         other call servers (a router running CME, or another
 *                      CUCM) and the route patterns dialled over each.
 *
 * The form is a draft, as on the Server: nothing changes until Save, which
 * sends the whole configuration (an invalid field comes back with the
 * reason).  Registrations and calls refresh on their own.
 */

import { useCallback, useEffect, useId, useRef, useState } from "react";
import { Plus, RotateCcw, Save, Trash2 } from "lucide-react";
import {
  getCucm,
  resetCucmPhones,
  saveCucm,
  type CucmConfig,
  type CucmStatus,
} from "@/lib/simulation-api";

type Tab = "system" | "phones" | "numbers" | "trunks";

const REFRESH_MS = 2500;
const INPUT = "w-full min-w-0 rounded border border-line bg-panel px-1.5 py-1 font-mono text-[12px] text-fg " +
  "outline-none focus:border-accent";
const TH = "text-left text-[11px] font-semibold text-fg-muted";
const ADD = "mt-1 flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay";
const ICON_BTN = "rounded p-1 text-fg-muted hover:text-danger";

/** The editable part of the state (what Save sends). */
function draftOf(state: CucmStatus): CucmConfig {
  return {
    auto_registration: { ...state.auto_registration },
    directory_numbers: state.directory_numbers.map((d) => ({ ...d })),
    phones: state.phones.map((p) => ({ mac: p.mac, description: p.description, number: p.number })),
    sip_trunks: state.sip_trunks.map((t) => ({ ...t, route_patterns: [...t.route_patterns] })),
  };
}

/** A MAC as CUCM names the phone: SEP and twelve hex digits. */
function sepName(mac: string): string {
  const hex = mac.replace(/[^0-9a-fA-F]/g, "").toUpperCase();
  return hex.length === 12 ? `SEP${hex}` : mac;
}

function errorText(err: unknown, fallback: string): string {
  return (err as { error?: { message?: string } })?.error?.message ?? fallback;
}

export function CucmPanel({ sessionId, deviceId }: { sessionId: string; deviceId: string }) {
  const [tab, setTab] = useState<Tab>("system");
  const [live, setLive] = useState<CucmStatus | null>(null);
  const [draft, setDraft] = useState<CucmConfig | null>(null);
  const [dirty, setDirty] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const dirtyRef = useRef(false);
  dirtyRef.current = dirty;

  const load = useCallback(async () => {
    try {
      const state = await getCucm(sessionId, deviceId);
      setLive(state);
      if (!dirtyRef.current) setDraft(draftOf(state));
    } catch {
      /* the lab stopped or is busy: try again next tick */
    }
  }, [sessionId, deviceId]);

  useEffect(() => {
    void load();
    const id = window.setInterval(() => void load(), REFRESH_MS);
    return () => window.clearInterval(id);
  }, [load]);

  function edit(update: (d: CucmConfig) => CucmConfig) {
    setDraft((d) => (d ? update(d) : d));
    setDirty(true);
    setMessage(null);
  }

  async function save() {
    if (!draft) return;
    setBusy(true);
    try {
      // A trailing comma in a route-pattern field leaves an empty pattern.
      const config = { ...draft, sip_trunks: draft.sip_trunks.map((t) => (
        { ...t, route_patterns: t.route_patterns.filter(Boolean) })) };
      const state = await saveCucm(sessionId, deviceId, config);
      setLive(state);
      setDraft(draftOf(state));
      setDirty(false);
      setMessage({ ok: true, text: "Saved. Reset a phone to send it a changed line." });
    } catch (err) {
      setMessage({ ok: false, text: errorText(err, "Could not save.") });
    } finally {
      setBusy(false);
    }
  }

  async function reset(mac?: string) {
    setBusy(true);
    try {
      setLive(await resetCucmPhones(sessionId, deviceId, mac));
      setMessage({ ok: true, text: mac ? `Reset ${sepName(mac)}: it registers again.`
                                       : "Reset every phone: they register again." });
    } catch (err) {
      setMessage({ ok: false, text: errorText(err, "Could not reset.") });
    } finally {
      setBusy(false);
    }
  }

  function discard() {
    if (live) setDraft(draftOf(live));
    setDirty(false);
    setMessage(null);
  }

  if (!draft || !live) {
    return <p className="p-4 text-xs text-fg-subtle">Loading CUCM Administration…</p>;
  }

  const tabs: { id: Tab; label: string; count?: number }[] = [
    { id: "system", label: "System" },
    { id: "phones", label: "Phones", count: draft.phones.length },
    { id: "numbers", label: "Directory Numbers", count: draft.directory_numbers.length },
    { id: "trunks", label: "SIP Trunks", count: draft.sip_trunks.length },
  ];

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface text-xs">
      <div className="flex shrink-0 flex-wrap items-center gap-x-1 gap-y-1 border-b border-line px-2 py-1">
        <span className="mr-2 hidden font-semibold text-fg md:inline">Cisco Unified CM Administration</span>
        <div className="flex flex-wrap items-center gap-1" role="tablist" aria-label="CUCM Administration">
          {tabs.map((t) => (
            <button key={t.id} type="button" data-ripple role="tab" aria-selected={tab === t.id}
              onClick={() => setTab(t.id)}
              className={"flex items-center gap-1.5 rounded px-2.5 py-1 " +
                (tab === t.id ? "bg-panel font-semibold text-accent ring-1 ring-inset ring-line"
                              : "text-fg-muted hover:text-fg")}>
              {t.label}
              {t.count !== undefined && (
                <span className="rounded bg-overlay px-1 text-[10px] font-semibold text-fg-muted">{t.count}</span>
              )}
            </button>
          ))}
        </div>
        <div className="ml-auto flex items-center gap-1.5">
          {dirty && (
            <button type="button" data-ripple onClick={discard} className="rounded px-2 py-1 text-fg-muted hover:text-fg">
              Discard
            </button>
          )}
          <button type="button" data-ripple onClick={() => void save()} disabled={!dirty || busy}
            className="flex items-center gap-1 rounded border border-ok bg-ok px-2.5 py-1 font-semibold text-white disabled:opacity-40">
            <Save size={12} aria-hidden="true" /> {busy && dirty ? "Saving…" : "Save"}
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
        {tab === "system" && <SystemTab draft={draft} live={live} edit={edit} />}
        {tab === "phones" && (
          <PhonesTab draft={draft} live={live} edit={edit} busy={busy} dirty={dirty} onReset={(mac) => void reset(mac)} />
        )}
        {tab === "numbers" && <NumbersTab draft={draft} live={live} edit={edit} />}
        {tab === "trunks" && <TrunksTab draft={draft} live={live} edit={edit} />}
      </div>
    </div>
  );
}

type TabProps = {
  draft: CucmConfig;
  live: CucmStatus;
  edit: (update: (d: CucmConfig) => CucmConfig) => void;
};

function Stat({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="min-w-[120px] rounded-lg border border-line bg-panel px-3 py-2">
      <div className="text-[11px] text-fg-muted">{label}</div>
      <div className="mt-0.5 font-mono text-sm font-semibold text-fg">{value}</div>
    </div>
  );
}

function SystemTab({ draft, live, edit }: TabProps) {
  const ids = useId();
  const auto = draft.auto_registration;
  const setAuto = (patch: Partial<CucmConfig["auto_registration"]>) =>
    edit((d) => ({ ...d, auto_registration: { ...d.auto_registration, ...patch } }));
  const { server, calls } = live;
  return (
    <>
      <div className="mb-4 flex flex-wrap gap-2">
        <Stat label="Server address" value={server.address ?? "no address"} />
        <Stat label="Phones registered" value={`${server.registered} / ${server.phones}`} />
        <Stat label="Capacity" value={`${server.max_phones} phones`} />
        <Stat label="Active calls" value={calls.length} />
      </div>
      {!server.address && (
        <p className="mb-3 text-warn">
          The CUCM has no address yet: give it a static address in its Edit dialog.
        </p>
      )}

      <h3 className="mb-1 font-semibold text-fg">Auto-registration</h3>
      <p className="mb-2 max-w-2xl text-fg-subtle">
        A phone that is not in the database takes the next free number in this range and is added
        to Phones. Turn it off to accept only the phones you add. Phones find this server through
        DHCP option 150: <code className="font-mono">option 150 ip {server.address ?? "<this address>"}</code> in
        a router or switch DHCP pool, or this address as the TFTP server of a Server&apos;s DHCP pool.
      </p>
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <label htmlFor={`${ids}-auto`} className="flex cursor-pointer items-center gap-2 pb-1 font-semibold text-fg">
          <input id={`${ids}-auto`} type="checkbox" checked={auto.enabled}
            onChange={(e) => setAuto({ enabled: e.target.checked })} className="accent-accent" />
          Auto-registration on
        </label>
        <label className="flex flex-col gap-0.5 text-[11px] text-fg-muted">
          Starting directory number
          <input className={INPUT + " w-28"} inputMode="numeric" value={auto.start} disabled={!auto.enabled}
            onChange={(e) => setAuto({ start: e.target.value })} />
        </label>
        <label className="flex flex-col gap-0.5 text-[11px] text-fg-muted">
          Ending directory number
          <input className={INPUT + " w-28"} inputMode="numeric" value={auto.end} disabled={!auto.enabled}
            onChange={(e) => setAuto({ end: e.target.value })} />
        </label>
      </div>

      <h3 className="mb-1 font-semibold text-fg">Active calls</h3>
      {calls.length === 0 ? (
        <p className="text-fg-subtle">No calls. Dial from a phone&apos;s keypad.</p>
      ) : (
        <div className="overflow-x-auto">
          <table className="font-mono">
            <thead><tr className="text-left text-fg-muted">
              <th className="pr-6 font-semibold">Calling</th><th className="pr-6 font-semibold">Called</th>
              <th className="pr-6 font-semibold">State</th><th className="font-semibold">Via</th>
            </tr></thead>
            <tbody>
              {calls.map((c) => (
                <tr key={c.id}>
                  <td className="pr-6">{c.calling}</td>
                  <td className="pr-6">{c.called}</td>
                  <td className={"pr-6 " + (c.state === "connected" ? "text-ok" : "text-fg-muted")}>{c.state}</td>
                  <td>{c.trunk ? `SIP trunk ${c.trunk}` : "local"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function StatusPill({ registered }: { registered: boolean }) {
  return (
    <span className={"inline-flex items-center gap-1 whitespace-nowrap rounded px-1.5 py-0.5 text-[10px] font-semibold " +
      (registered ? "bg-ok/15 text-ok" : "bg-overlay text-fg-subtle")}>
      <span aria-hidden="true" className={"h-1.5 w-1.5 rounded-full " + (registered ? "bg-ok" : "bg-fg-subtle")} />
      {registered ? "Registered" : "Unregistered"}
    </span>
  );
}

function PhonesTab({ draft, live, edit, busy, dirty, onReset }: TabProps & {
  busy: boolean; dirty: boolean; onReset: (mac?: string) => void;
}) {
  const status = new Map(live.phones.map((p) => [p.mac, p]));
  const setPhone = (i: number, patch: Partial<CucmConfig["phones"][number]>) =>
    edit((d) => ({ ...d, phones: d.phones.map((p, k) => (k === i ? { ...p, ...patch } : p)) }));
  const taken = new Set(draft.phones.map((p) => p.number).filter(Boolean));
  return (
    <>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <p className="max-w-2xl text-fg-subtle">
          The phones in the database. A phone registers when its MAC is here (or auto-registration
          gives it a number). After changing a line, Save, then Reset the phone.
        </p>
        <button type="button" data-ripple onClick={() => onReset()} disabled={busy || dirty || draft.phones.length === 0}
          title={dirty ? "Save first" : undefined}
          className="ml-auto flex items-center gap-1 rounded border border-line px-2 py-1 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-40">
          <RotateCcw size={12} aria-hidden="true" /> Reset all
        </button>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[720px] border-separate border-spacing-x-1 border-spacing-y-1">
          <thead><tr>
            <th className={TH}>Device name (MAC)</th><th className={TH}>Description</th>
            <th className={TH}>Directory number</th><th className={TH}>Status</th>
            <th className={TH}>IP address</th><th />
          </tr></thead>
          <tbody>
            {draft.phones.map((p, i) => {
              const s = status.get(p.mac);
              return (
                <tr key={i}>
                  <td><input aria-label="MAC address" className={INPUT} value={p.mac} placeholder="SEP0011.2233.4455"
                    onChange={(e) => setPhone(i, { mac: e.target.value })} /></td>
                  <td><input aria-label="Description" className={INPUT} value={p.description} placeholder="Reception"
                    onChange={(e) => setPhone(i, { description: e.target.value })} /></td>
                  <td>
                    <select aria-label="Directory number" className={INPUT} value={p.number}
                      onChange={(e) => setPhone(i, { number: e.target.value })}>
                      <option value="">(none)</option>
                      {draft.directory_numbers.filter((d) => d.number).map((d) => (
                        <option key={d.number} value={d.number} disabled={d.number !== p.number && taken.has(d.number)}>
                          {d.number}{d.name ? ` — ${d.name}` : ""}
                        </option>
                      ))}
                    </select>
                  </td>
                  <td className="px-1">{s ? <StatusPill registered={s.status === "registered"} />
                                           : <span className="text-fg-subtle">not saved</span>}</td>
                  <td className="px-1 font-mono text-fg-muted">{s?.ip ?? "—"}</td>
                  <td className="whitespace-nowrap">
                    <button type="button" data-ripple aria-label={`Reset ${sepName(p.mac)}`} title="Reset"
                      disabled={!s || busy} onClick={() => onReset(p.mac)}
                      className="rounded p-1 text-fg-muted hover:text-accent disabled:opacity-30">
                      <RotateCcw size={13} aria-hidden="true" />
                    </button>
                    <button type="button" data-ripple aria-label={`Delete ${sepName(p.mac) || `phone ${i + 1}`}`} title="Delete"
                      className={ICON_BTN}
                      onClick={() => edit((d) => ({ ...d, phones: d.phones.filter((_, k) => k !== i) }))}>
                      <Trash2 size={13} aria-hidden="true" />
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      {draft.phones.length === 0 && (
        <p className="mt-1 text-fg-subtle">No phones yet. Start the lab with auto-registration on, or add one by MAC.</p>
      )}
      <button type="button" data-ripple className={ADD}
        onClick={() => edit((d) => ({ ...d, phones: [...d.phones, { mac: "", description: "", number: "" }] }))}>
        <Plus size={12} aria-hidden="true" /> Add phone
      </button>
    </>
  );
}

function NumbersTab({ draft, live, edit }: TabProps) {
  const setDn = (i: number, patch: Partial<CucmConfig["directory_numbers"][number]>) =>
    edit((d) => ({ ...d, directory_numbers: d.directory_numbers.map((n, k) => (k === i ? { ...n, ...patch } : n)) }));
  const onPhone = new Map(draft.phones.filter((p) => p.number).map((p) => [p.number, p]));
  const lineState = new Map(live.phones.filter((p) => p.number).map((p) => [p.number, p.line_state]));
  return (
    <>
      <p className="mb-2 max-w-2xl text-fg-subtle">
        Extensions and the name the called phone shows. A number is dialled from any phone on this
        CUCM; give it to a phone on the Phones tab.
      </p>
      <table className="w-full max-w-2xl border-separate border-spacing-x-1 border-spacing-y-1">
        <thead><tr>
          <th className={TH}>Directory number</th><th className={TH}>Display name</th>
          <th className={TH}>On phone</th><th />
        </tr></thead>
        <tbody>
          {draft.directory_numbers.map((n, i) => {
            const phone = onPhone.get(n.number);
            const state = lineState.get(n.number);
            return (
              <tr key={i}>
                <td className="w-32"><input aria-label="Directory number" className={INPUT} inputMode="numeric"
                  value={n.number} placeholder="1001" onChange={(e) => setDn(i, { number: e.target.value })} /></td>
                <td><input aria-label="Display name" className={INPUT} value={n.name} placeholder="Alice"
                  onChange={(e) => setDn(i, { name: e.target.value })} /></td>
                <td className="px-1 font-mono text-fg-muted">
                  {phone ? `${sepName(phone.mac)}${state && state !== "IDLE" && state !== "DOWN" ? ` · ${state.toLowerCase()}` : ""}` : "—"}
                </td>
                <td className="w-8">
                  <button type="button" data-ripple aria-label={`Delete number ${n.number || i + 1}`} className={ICON_BTN}
                    onClick={() => edit((d) => ({
                      ...d,
                      directory_numbers: d.directory_numbers.filter((_, k) => k !== i),
                      // A phone on a deleted number keeps no line.
                      phones: d.phones.map((p) => (p.number === n.number ? { ...p, number: "" } : p)),
                    }))}>
                    <Trash2 size={13} aria-hidden="true" />
                  </button>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <button type="button" data-ripple className={ADD}
        onClick={() => edit((d) => ({ ...d, directory_numbers: [...d.directory_numbers, { number: "", name: "" }] }))}>
        <Plus size={12} aria-hidden="true" /> Add directory number
      </button>
    </>
  );
}

function TrunksTab({ draft, edit }: TabProps) {
  const setTrunk = (i: number, patch: Partial<CucmConfig["sip_trunks"][number]>) =>
    edit((d) => ({ ...d, sip_trunks: d.sip_trunks.map((t, k) => (k === i ? { ...t, ...patch } : t)) }));
  return (
    <>
      <p className="mb-2 max-w-2xl text-fg-subtle">
        A SIP trunk to another call server: a router running CME (its <code className="font-mono">dial-peer
        voice … voip</code> points back at this CUCM) or another CUCM. Route patterns pick the numbers
        sent over it: <code className="font-mono">X</code> is one digit, <code className="font-mono">!</code> is
        one or more (<code className="font-mono">2XXX</code>, <code className="font-mono">9!</code>).
        Separate patterns with commas.
      </p>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] max-w-3xl border-separate border-spacing-x-1 border-spacing-y-1">
          <thead><tr>
            <th className={TH}>Trunk name</th><th className={TH}>Destination address</th>
            <th className={TH}>Route patterns</th><th />
          </tr></thead>
          <tbody>
            {draft.sip_trunks.map((t, i) => (
              <tr key={i}>
                <td><input aria-label="Trunk name" className={INPUT} value={t.name} placeholder="BRANCH"
                  onChange={(e) => setTrunk(i, { name: e.target.value })} /></td>
                <td><input aria-label="Destination address" className={INPUT} value={t.destination} placeholder="10.0.0.2"
                  onChange={(e) => setTrunk(i, { destination: e.target.value })} /></td>
                <td><input aria-label="Route patterns" className={INPUT} value={t.route_patterns.join(", ")}
                  placeholder="2XXX"
                  onChange={(e) => setTrunk(i, {
                    route_patterns: e.target.value.split(",").map((p) => p.trim()).filter((p, k, all) => p || k === all.length - 1),
                  })} /></td>
                <td className="w-8">
                  <button type="button" data-ripple aria-label={`Delete trunk ${t.name || i + 1}`} className={ICON_BTN}
                    onClick={() => edit((d) => ({ ...d, sip_trunks: d.sip_trunks.filter((_, k) => k !== i) }))}>
                    <Trash2 size={13} aria-hidden="true" />
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {draft.sip_trunks.length === 0 && <p className="mt-1 text-fg-subtle">No SIP trunks: calls stay on this CUCM.</p>}
      <button type="button" data-ripple className={ADD}
        onClick={() => edit((d) => ({ ...d, sip_trunks: [...d.sip_trunks, { name: "", destination: "", route_patterns: [] }] }))}>
        <Plus size={12} aria-hidden="true" /> Add SIP trunk
      </button>
    </>
  );
}
