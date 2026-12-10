"use client";

/**
 * CloudPanel — the Internet cloud's settings: the ISP address of each port
 * (the customer router's default route) and the hosts beyond the ISP.  The
 * cloud has no console.
 *
 * The form is a draft: nothing changes until Save, which sends all of it
 * (the API rejects an invalid field with the reason, shown under the bar).
 */

import { useCallback, useEffect, useState } from "react";
import { Plus, Save, Trash2 } from "lucide-react";
import type { CloudConfig, CloudHost } from "@/lib/deviceTypes";
import { getCloud, saveCloud } from "@/lib/simulation-api";

const RETRY_MS = 2500;
const INPUT = "w-full min-w-0 rounded border border-line bg-panel px-1.5 py-1 font-mono text-[12px] text-fg " +
  "outline-none focus:border-accent";
const HEADING = "mb-1.5 text-[11px] font-bold uppercase tracking-wider text-fg-muted";
const TH = "text-left text-[11px] font-semibold text-fg-muted";

export function CloudPanel({ sessionId, deviceId }: { sessionId: string; deviceId: string }) {
  const [saved, setSaved] = useState<CloudConfig | null>(null);
  const [draft, setDraft] = useState<CloudConfig | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const dirty = draft !== saved;

  const show = useCallback((config: CloudConfig) => { setSaved(config); setDraft(config); }, []);

  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;
    const load = () => {
      getCloud(sessionId, deviceId)
        .then((config) => { if (!stopped) show(config); })
        .catch(() => { if (!stopped) timer = window.setTimeout(load, RETRY_MS); });
    };
    load();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [sessionId, deviceId, show]);

  if (!draft || !saved) {
    return <p className="p-4 text-xs text-fg-muted">Loading the Internet cloud…</p>;
  }

  function edit(patch: Partial<CloudConfig>) {
    setDraft((d) => (d ? { ...d, ...patch } : d));
    setMessage(null);
  }
  const setPort = (i: number, address: string) =>
    edit({ ports: draft.ports.map((p, k) => (k === i ? { ...p, address } : p)) });
  const setHost = (i: number, patch: Partial<CloudHost>) =>
    edit({ hosts: draft.hosts.map((h, k) => (k === i ? { ...h, ...patch } : h)) });

  async function save() {
    if (!draft || !saved) return;
    setSaving(true);
    try {
      const config = await saveCloud(sessionId, deviceId, draft);
      const moved = config.ports.filter((p, i) => p.address !== saved.ports[i]?.address).map((p) => p.port);
      show(config);
      setMessage({ ok: true, text: moved.length
        ? `Saved. ${moved.join(", ")} went down and up with the new address. A router there with ip address dhcp follows by itself; otherwise change its address and default route too.`
        : "Saved. The Internet uses the new hosts now." });
    } catch (err) {
      setMessage({ ok: false,
        text: (err as { error?: { message?: string } })?.error?.message ?? "Could not save." });
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface text-xs text-fg">
      <div className="flex shrink-0 items-center gap-1.5 border-b border-line px-3 py-1">
        <span className="min-w-0 truncate text-fg-muted">Simulated: nothing leaves the lab</span>
        <div className="ml-auto flex shrink-0 items-center gap-1.5">
          {dirty && (
            <button type="button" data-ripple disabled={saving}
              onClick={() => { setDraft(saved); setMessage(null); }}
              className="rounded px-2 py-1 text-fg-muted hover:text-fg">Discard</button>
          )}
          <button type="button" data-ripple onClick={() => void save()} disabled={!dirty || saving}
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
      <fieldset disabled={saving} className="min-h-0 min-w-0 flex-1 overflow-auto p-3">
        <div className="grid gap-5 md:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
          <section>
            <h3 className={HEADING}>ISP ports</h3>
            <p className="mb-2 text-fg-muted">
              The router on a port gets its address and default route with{" "}
              <code className="font-mono">ip address dhcp</code>, or give it another address of the
              subnet and a default route to the ISP address. Subnets from /8 to /31 work. Leave a port
              empty to turn it off.
            </p>
            <table className="w-full max-w-xs border-separate border-spacing-y-1">
              <tbody>
                {draft.ports.map((p, i) => (
                  <tr key={p.port}>
                    <td className="w-12 pr-2 font-mono text-fg-muted">{p.port}</td>
                    <td><input aria-label={`ISP address on ${p.port}`} className={INPUT} value={p.address}
                      placeholder="203.0.113.1/24" onChange={(e) => setPort(i, e.target.value)} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-fg-muted">
              Packets from private addresses (10/8, 172.16/12, 192.168/16) are dropped: translate
              them with NAT.
            </p>
          </section>
          <section>
            <h3 className={HEADING}>Internet hosts</h3>
            <p className="mb-2 text-fg-muted">
              They answer ping and traceroute. A host marked DNS also answers lookups for every name
              here; if two hosts share a name, the first one is the answer.
            </p>
            <table className="w-full max-w-xl border-separate border-spacing-x-1 border-spacing-y-1">
              <thead><tr>
                <th className={TH}>Address</th><th className={TH}>Name</th><th className={TH}>DNS</th><th />
              </tr></thead>
              <tbody>
                {draft.hosts.map((h, i) => (
                  <tr key={i}>
                    <td className="w-36"><input aria-label={`Address of host ${i + 1}`} className={INPUT} value={h.address}
                      placeholder="198.18.5.10" onChange={(e) => setHost(i, { address: e.target.value })} /></td>
                    <td><input aria-label={`Name of host ${i + 1}`} className={INPUT} value={h.name}
                      placeholder="www.mycompany.com" onChange={(e) => setHost(i, { name: e.target.value })} /></td>
                    <td className="w-8 text-center"><input type="checkbox" checked={h.dns} className="accent-accent"
                      aria-label={`Host ${i + 1} is a DNS server`}
                      onChange={(e) => setHost(i, { dns: e.target.checked })} /></td>
                    <td className="w-8">
                      <button type="button" data-ripple aria-label={`Remove host ${h.address || i + 1}`}
                        className="rounded p-1 text-fg-muted hover:text-danger"
                        onClick={() => edit({ hosts: draft.hosts.filter((_, k) => k !== i) })}>
                        <Trash2 size={13} aria-hidden="true" />
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
            <button type="button" data-ripple
              className="mt-1 flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay"
              onClick={() => edit({ hosts: [...draft.hosts, { address: "", name: "", dns: false }] })}>
              <Plus size={12} aria-hidden="true" /> Add host
            </button>
          </section>
        </div>
      </fieldset>
    </div>
  );
}
