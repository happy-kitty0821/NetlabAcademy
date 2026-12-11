"use client";

/**
 * GenericPanel — the settings and status of a generic (vendor-neutral)
 * switch or router, and the hub's status.  These devices have no console.
 *
 * Settings are a draft: nothing changes until Apply, which sends all of it.
 * The device then restarts its configuration with them, without dropping
 * its links (a bad field comes back with the reason, under the bar).  The
 * Status tab refreshes every few seconds while it is open.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Activity, Check as CheckIcon, Undo2 } from "lucide-react";
import {
  getGeneric, saveGeneric, type GenericDevice, type GenericRouterSettings, type GenericSwitchSettings,
} from "@/lib/simulation-api";
import { SWITCH_TABS, SwitchSettings, type SwitchTab } from "./SwitchSettings";
import { ROUTER_TABS, RouterSettings, type RouterTab } from "./RouterSettings";
import { HubStatusView, RouterStatusView, SwitchStatusView } from "./StatusView";

const RETRY_MS = 2500;
const STATUS_MS = 3000;

type Tab = SwitchTab | RouterTab | "status";
type Settings = GenericSwitchSettings | GenericRouterSettings;

export function GenericPanel({ sessionId, deviceId }: { sessionId: string; deviceId: string }) {
  const [device, setDevice] = useState<GenericDevice | null>(null);
  const [draft, setDraft] = useState<Settings | null>(null);
  const [tab, setTab] = useState<Tab | null>(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);
  const draftRef = useRef<Settings | null>(null);

  const show = useCallback((d: GenericDevice, keepDraft = false) => {
    setDevice(d);
    if (!keepDraft) {
      setDraft(d.settings);
      draftRef.current = d.settings;
    }
    setTab((t) => t ?? (d.kind === "switch" ? "ports" : d.kind === "router" ? "interfaces" : "status"));
  }, []);

  // First load, retrying while the lab starts.
  useEffect(() => {
    let stopped = false;
    let timer: number | undefined;
    const load = () => {
      getGeneric(sessionId, deviceId)
        .then((d) => { if (!stopped) show(d); })
        .catch(() => { if (!stopped) timer = window.setTimeout(load, RETRY_MS); });
    };
    load();
    return () => { stopped = true; window.clearTimeout(timer); };
  }, [sessionId, deviceId, show]);

  // The Status tab follows the device; the draft is left alone.
  useEffect(() => {
    if (tab !== "status") return;
    const timer = window.setInterval(() => {
      getGeneric(sessionId, deviceId).then((d) => show(d, true)).catch(() => {});
    }, STATUS_MS);
    return () => window.clearInterval(timer);
  }, [tab, sessionId, deviceId, show]);

  if (!device || !tab) {
    return <p className="p-4 text-xs text-fg-muted">Loading the device…</p>;
  }

  const dirty = draft !== null && JSON.stringify(draft) !== JSON.stringify(device.settings);
  const edit = (next: Settings) => { setDraft(next); draftRef.current = next; setMessage(null); };

  async function apply() {
    if (!draftRef.current) return;
    setSaving(true);
    try {
      const d = await saveGeneric(sessionId, deviceId, draftRef.current);
      show(d);
      const errors = "errors" in d ? d.errors ?? [] : [];
      setMessage(errors.length
        ? { ok: false, text: `Applied, but some settings did not take: ${errors.join("; ")}` }
        : { ok: true, text: "Applied. The device runs with these settings now; Stop or Save keeps them with the lab." });
    } catch (err) {
      setMessage({ ok: false, text: (err as { error?: { message?: string } })?.error?.message ?? "Could not apply the settings." });
    } finally {
      setSaving(false);
    }
  }

  const tabs: { id: Tab; label: string }[] = [
    ...(device.kind === "switch" ? SWITCH_TABS : device.kind === "router" ? ROUTER_TABS : []),
    { id: "status", label: "Status" },
  ];

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface text-xs text-fg">
      <div className="flex shrink-0 items-center gap-1 border-b border-line px-2 py-1">
        <div role="tablist" aria-label="Device settings" className="flex min-w-0 flex-1 gap-0.5 overflow-x-auto">
          {tabs.map((t) => (
            <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} data-ripple
              onClick={() => setTab(t.id)}
              className={"flex shrink-0 items-center gap-1 whitespace-nowrap rounded px-2.5 py-1 " +
                (tab === t.id ? "bg-panel font-semibold text-accent ring-1 ring-inset ring-line" : "text-fg-muted hover:text-fg")}>
              {t.id === "status" && <Activity size={12} aria-hidden="true" />} {t.label}
            </button>
          ))}
        </div>
        {device.kind !== "hub" && (
          <div className="flex shrink-0 items-center gap-1.5 pl-2">
            {dirty && (
              <button type="button" data-ripple disabled={saving}
                onClick={() => { setDraft(device.settings); draftRef.current = device.settings; setMessage(null); }}
                className="flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:text-fg">
                <Undo2 size={12} aria-hidden="true" /> Discard</button>
            )}
            <button type="button" data-ripple onClick={() => void apply()} disabled={!dirty || saving}
              className="flex items-center gap-1 rounded border border-ok bg-ok px-2.5 py-1 font-semibold text-white disabled:opacity-40">
              <CheckIcon size={12} aria-hidden="true" /> {saving ? "Applying…" : "Apply"}
            </button>
          </div>
        )}
      </div>
      {message && (
        <p role={message.ok ? "status" : "alert"}
          className={"shrink-0 border-b border-line px-3 py-1.5 " + (message.ok ? "text-ok" : "text-danger")}>
          {message.text}
        </p>
      )}
      <fieldset disabled={saving} className="min-h-0 min-w-0 flex-1 overflow-auto p-3">
        {tab === "status" ? (
          device.kind === "switch" ? <SwitchStatusView status={device.status} lldp={device.settings.lldp} />
          : device.kind === "router" ? <RouterStatusView status={device.status} lldp={device.settings.lldp} />
          : <HubStatusView status={device.status} />
        ) : device.kind === "switch" && draft ? (
          <SwitchSettings tab={tab as SwitchTab} draft={draft as GenericSwitchSettings} edit={edit} />
        ) : device.kind === "router" && draft ? (
          <RouterSettings tab={tab as RouterTab} draft={draft as GenericRouterSettings} edit={edit} />
        ) : null}
      </fieldset>
    </div>
  );
}
