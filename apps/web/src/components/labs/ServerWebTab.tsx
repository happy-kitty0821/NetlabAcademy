"use client";

/**
 * ServerWebTab — the Web tab of the Server appliance's Services panel: HTTP
 * and HTTPS on or off (part of the panel's draft, sent by its Save), the
 * server's pages with an editor (a page has its own Save and is on the server
 * at once), and the log of requests.
 *
 * Text typed but not saved is kept while the workspace is open, so a look at
 * the browser or the console doesn't lose it.
 */

import { useEffect, useId, useState } from "react";
import { FileCode2, Plus, RefreshCw, RotateCcw, Save, Trash2 } from "lucide-react";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { changeWebPage, readWebPage, type ServerServices, type WebServiceData } from "@/lib/simulation-api";

const TOOL = "flex items-center gap-1 rounded px-2 py-1 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-40";
const MAX_BYTES = 64 * 1024;
const NAME = /^[A-Za-z0-9][A-Za-z0-9._-]*\.(html|htm|css|txt)$/i;

const NEW_HTML = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>New page</title>
  <link rel="stylesheet" href="style.css">
</head>
<body>
  <main>
    <h1>New page</h1>
    <p><a href="/">Home</a></p>
  </main>
</body>
</html>
`;

/** Unsaved text of each server's pages: "session device" -> page -> text. */
const unsaved = new Map<string, Record<string, string>>();

function bytes(n: number): string {
  return n < 1024 ? `${n} B` : `${(n / 1024).toFixed(1)} KB`;
}

function reason(err: unknown, fallback: string): string {
  return (err as { error?: { message?: string } })?.error?.message ?? fallback;
}

export function WebTab({ web, live, sessionId, deviceId, clock, onChange, onState, onClear, onRefresh }: {
  web: WebServiceData;
  live: WebServiceData;
  sessionId: string;
  deviceId: string;
  clock: (seconds: number) => string;
  onChange: (patch: Partial<WebServiceData>) => void;
  /** The server's state after a page changed. */
  onState: (state: ServerServices) => void;
  onClear: () => Promise<void>;
  onRefresh: () => void;
}) {
  const ids = useId();
  const confirm = useConfirm();
  const key = `${sessionId} ${deviceId}`;
  const [drafts, setDraftsState] = useState<Record<string, string>>(() => unsaved.get(key) ?? {});
  const [selected, setSelected] = useState("index.html");
  const [stored, setStored] = useState<{ name: string; text: string } | null>(null);
  const [newName, setNewName] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<{ ok: boolean; text: string } | null>(null);

  const pages = live.pages ?? [];
  const missing = live.missing_defaults ?? [];
  const log = [...(live.log ?? [])].reverse();
  const current = pages.find((p) => p.name === selected);
  const draft = drafts[selected];
  const saved = stored?.name === selected ? stored.text : null;
  const text = draft ?? saved;
  const size = text === null ? 0 : new TextEncoder().encode(text).length;
  const onServer = !!current;

  const setDrafts = (next: Record<string, string>) => {
    unsaved.set(key, next);
    setDraftsState(next);
  };
  const dropDraft = (name: string) => {
    const rest = { ...drafts };
    delete rest[name];
    setDrafts(rest);
  };

  // Read the selected page's text from the server.
  useEffect(() => {
    if (!onServer) return;
    let stale = false;
    readWebPage(sessionId, deviceId, selected).then(
      (page) => { if (!stale) setStored(page); },
      (err) => { if (!stale) setMessage({ ok: false, text: reason(err, "Could not open the page.") }); });
    return () => { stale = true; };
  }, [sessionId, deviceId, selected, onServer]);

  async function change(action: Parameters<typeof changeWebPage>[2], done: string): Promise<boolean> {
    setBusy(true);
    setMessage(null);
    try {
      onState(await changeWebPage(sessionId, deviceId, action));
      setMessage({ ok: true, text: done });
      return true;
    } catch (err) {
      setMessage({ ok: false, text: reason(err, "Could not change the page.") });
      return false;
    } finally {
      setBusy(false);
    }
  }

  async function savePage() {
    if (draft === undefined) return;
    if (await change({ action: "save_page", name: selected, text: draft }, `${selected} saved.`)) {
      setStored({ name: selected, text: draft });
      dropDraft(selected);
    }
  }

  async function restore(name: string) {
    if (pages.some((p) => p.name === name) || drafts[name] !== undefined) {
      const ok = await confirm({
        title: `Restore ${name}?`,
        message: "Your version of this page is replaced by the one every server starts with.",
        confirmLabel: "Restore page", tone: "warning",
        from: { label: "Your page", icon: FileCode2 }, to: { label: "Default page", icon: RotateCcw },
      });
      if (!ok) return;
    }
    if (await change({ action: "restore_page", name }, `${name} is the default page again.`)) {
      dropDraft(name);
      setSelected(name);
      try {
        setStored(await readWebPage(sessionId, deviceId, name));
      } catch {
        setStored(null);
      }
    }
  }

  async function remove() {
    if (onServer) {
      const ok = await confirm({
        title: `Delete ${selected}?`,
        message: selected === "index.html" ? "Without a home page, the server's address answers 404 Not Found."
          : "The page is deleted from this server.",
        confirmLabel: "Delete page", tone: "danger",
        from: { label: selected, icon: FileCode2 }, to: { label: "Deleted", icon: Trash2 },
      });
      if (!ok || !(await change({ action: "delete_page", name: selected }, `${selected} deleted.`))) return;
    }
    dropDraft(selected);
    setStored(null);
    setSelected(pages.find((p) => p.name !== selected)?.name ?? "");
  }

  function create() {
    const name = newName.trim();
    if (!NAME.test(name) || name.length > 64) {
      setMessage({ ok: false, text: "Use letters, digits, '.', '_' or '-', ending in .html, .htm, .css or .txt." });
      return;
    }
    if (!pages.some((p) => p.name === name) && drafts[name] === undefined) {
      setDrafts({ ...drafts, [name]: /\.html?$/i.test(name) ? NEW_HTML : "" });
    }
    setSelected(name);
    setNewName("");
    setMessage(null);
  }

  const names = Array.from(new Set([...pages.map((p) => p.name), ...Object.keys(drafts)])).sort();

  return (
    <>
      <div className="flex flex-wrap gap-x-6">
        {([["http", "HTTP (TCP 80)"], ["https", "HTTPS (TCP 443)"]] as const).map(([field, label]) => (
          <label key={field} htmlFor={`${ids}-${field}`}
            className="mb-3 flex w-fit cursor-pointer items-center gap-2 font-semibold text-fg">
            <input id={`${ids}-${field}`} type="checkbox" checked={web[field]} className="accent-accent"
              onChange={(e) => onChange({ [field]: e.target.checked })} />
            {label}
          </label>
        ))}
      </div>
      <p className="mb-3 text-fg-subtle">
        A PC opens these pages in its Browser, or with <code className="font-mono">curl</code>, by this
        server&apos;s address or a name from a DNS server. The address alone opens{" "}
        <code className="font-mono">index.html</code>; a page that doesn&apos;t exist answers with{" "}
        <code className="font-mono">404.html</code>. HTTPS is simulated with a self-signed certificate.
        Scripts in a page don&apos;t run.
      </p>

      <div className="grid gap-3 md:grid-cols-[14rem_minmax(0,1fr)]">
        <section aria-label="Pages">
          <h3 className="mb-1 font-semibold text-fg">Pages</h3>
          <ul className="max-h-64 overflow-auto rounded border border-line bg-panel">
            {names.length === 0 && <li className="px-2 py-1.5 text-fg-subtle">No pages.</li>}
            {names.map((name) => {
              const page = pages.find((p) => p.name === name);
              return (
                <li key={name}>
                  <button aria-current={name === selected ? "true" : undefined}
                    onClick={() => { setSelected(name); setMessage(null); }}
                    className={"flex w-full items-center gap-2 px-2 py-1 text-left font-mono hover:bg-overlay " +
                      (name === selected ? "bg-overlay font-semibold text-accent" : "text-fg")}>
                    <span className="min-w-0 flex-1 truncate" title={name}>{name}</span>
                    {drafts[name] !== undefined
                      ? <span className="shrink-0 font-sans text-[10px] font-semibold text-warn">Not saved</span>
                      : <span className="shrink-0 text-[11px] font-normal text-fg-subtle">{bytes(page?.size ?? 0)}</span>}
                  </button>
                </li>
              );
            })}
          </ul>
          <form className="mt-1 flex gap-1" onSubmit={(e) => { e.preventDefault(); create(); }}>
            <label htmlFor={`${ids}-new`} className="sr-only">Name of the new page</label>
            <input id={`${ids}-new`} value={newName} onChange={(e) => setNewName(e.target.value)} maxLength={64}
              placeholder="about.html" spellCheck={false} autoComplete="off"
              className="min-w-0 flex-1 rounded border border-line bg-panel px-1.5 py-1 font-mono text-[12px] text-fg outline-none focus:border-accent" />
            <button type="submit" data-ripple className="flex items-center gap-1 rounded px-1.5 py-1 text-accent hover:bg-overlay">
              <Plus size={12} aria-hidden="true" /> New page
            </button>
          </form>
          {missing.map((name) => (
            <button key={name} onClick={() => void restore(name)} disabled={busy} className={TOOL + " mt-1"}>
              <RotateCcw size={12} aria-hidden="true" /> Put back {name}
            </button>
          ))}
        </section>

        <section aria-label="Page editor" className="min-w-0">
          <div className="mb-1 flex flex-wrap items-center gap-1">
            <h3 className="mr-auto min-w-0 truncate font-mono font-semibold text-fg">{selected || "No page selected"}</h3>
            {text !== null && (
              <span className={"px-1 font-mono text-[11px] " + (size > MAX_BYTES ? "text-danger" : "text-fg-subtle")}>
                {bytes(size)} of 64 KB
              </span>
            )}
            {draft !== undefined && onServer && (
              <button onClick={() => dropDraft(selected)} disabled={busy} className={TOOL}>Undo changes</button>
            )}
            {current?.default && (current.changed || draft !== undefined) && (
              <button onClick={() => void restore(selected)} disabled={busy} className={TOOL}>
                <RotateCcw size={12} aria-hidden="true" /> Restore default
              </button>
            )}
            <button onClick={() => void remove()} disabled={busy || text === null}
              className={TOOL + " hover:text-danger"}>
              <Trash2 size={12} aria-hidden="true" /> Delete
            </button>
            <button data-ripple onClick={() => void savePage()} disabled={busy || draft === undefined || size > MAX_BYTES}
              className="flex items-center gap-1 rounded border border-ok bg-ok px-2.5 py-1 font-semibold text-white disabled:opacity-40">
              <Save size={12} aria-hidden="true" /> Save page
            </button>
          </div>
          <label htmlFor={`${ids}-text`} className="sr-only">Text of {selected}</label>
          <textarea id={`${ids}-text`} value={text ?? ""} disabled={text === null || busy} spellCheck={false} wrap="off"
            onChange={(e) => {
              if (e.target.value === saved) dropDraft(selected);
              else setDrafts({ ...drafts, [selected]: e.target.value });
            }}
            className="h-64 w-full resize-y rounded border border-line bg-panel p-2 font-mono text-[12px] leading-5 text-fg outline-none focus:border-accent disabled:opacity-60" />
          {message && (
            <p role={message.ok ? "status" : "alert"} className={"mt-1 " + (message.ok ? "text-ok" : "text-danger")}>
              {message.text}
            </p>
          )}
        </section>
      </div>

      <div className="mb-1 mt-4 flex flex-wrap items-center gap-3">
        <h3 className="font-semibold text-fg">Requests</h3>
        <div className="ml-auto flex gap-1">
          <button onClick={onRefresh} className={TOOL}><RefreshCw size={12} aria-hidden="true" /> Refresh</button>
          <button onClick={() => void onClear()} disabled={log.length === 0} className={TOOL + " hover:text-danger"}>
            <Trash2 size={12} aria-hidden="true" /> Clear
          </button>
        </div>
      </div>
      {log.length === 0 ? (
        <p className="text-fg-subtle">No requests yet.</p>
      ) : (
        <div className="max-h-64 overflow-auto">
          <table className="w-full min-w-[600px] font-mono">
            <thead><tr className="text-left text-fg-muted">
              <th className="pr-4 font-semibold">Time</th><th className="pr-4 font-semibold">From</th>
              <th className="pr-4 font-semibold">Request</th><th className="pr-4 font-semibold">Host</th>
              <th className="pr-4 font-semibold">Status</th><th className="font-semibold">Size</th>
            </tr></thead>
            <tbody>
              {log.map((e) => (
                <tr key={e.seq} className="align-top">
                  <td className="whitespace-nowrap pr-4 text-fg-muted">{clock(e.received)}</td>
                  <td className="pr-4">{e.client}</td>
                  <td className="break-all pr-4">{e.protocol.toUpperCase()} {e.method} {e.path}</td>
                  <td className="break-all pr-4">{e.host}</td>
                  <td className={"pr-4 " + (e.status >= 400 ? "text-danger" : "text-ok")}>{e.status}</td>
                  <td className="whitespace-nowrap">{bytes(e.size)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
