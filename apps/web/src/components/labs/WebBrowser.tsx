"use client";

/**
 * WebBrowser — the web browser of a PC or the Server appliance.  It opens
 * pages through the lab's network (DNS, TCP, HTTP or HTTPS, all in the packet
 * trace), so what is broken in the lab is broken here: the error names the
 * step that failed.
 *
 * A page is shown in an iframe that can't run scripts, send forms, open
 * windows or load anything (lib/webPage.ts).  "allow-same-origin" without
 * "allow-scripts" is what lets this component, and only it, see clicks on the
 * page's links; it then opens the link through the lab.
 */

import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Globe, RotateCw, ShieldAlert, Unlock } from "lucide-react";
import { browse, type BrowserPage } from "@/lib/simulation-api";
import { LINK, linkTarget, pageTitle, safePage } from "@/lib/webPage";

const NAV = "rounded p-1.5 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-40 disabled:hover:bg-transparent";

/** What each error means, and where to look (the code is the one Chrome shows). */
const ERRORS: Record<Exclude<BrowserPage["error"], "">, { code: string; what: (host: string) => string; look: string }> = {
  name: {
    code: "ERR_NAME_NOT_RESOLVED",
    what: (h) => `${h}'s address could not be found.`,
    look: "Check this device's DNS server with ipconfig /all, then the name with nslookup.",
  },
  refused: {
    code: "ERR_CONNECTION_REFUSED",
    what: (h) => `${h} refused to connect.`,
    look: "The device answers, but nothing listens on that port. Is HTTP or HTTPS on in the server's Web tab?",
  },
  "timed out": {
    code: "ERR_CONNECTION_TIMED_OUT",
    what: (h) => `${h} took too long to respond.`,
    look: "No answer came back. Check the address, the cables and the route in both directions.",
  },
  unreachable: {
    code: "ERR_ADDRESS_UNREACHABLE",
    what: (h) => `${h} is unreachable.`,
    look: "A router on the way has no route to it, or an access list blocks it.",
  },
  "no route": {
    code: "ERR_INTERNET_DISCONNECTED",
    what: () => "This device can't send to that network.",
    look: "Check its IP address and default gateway with ipconfig.",
  },
  tls: {
    code: "ERR_SSL_PROTOCOL_ERROR",
    what: (h) => `${h} sent an invalid response.`,
    look: "That port doesn't speak HTTPS. Use http://, or port 443.",
  },
  lost: {
    code: "ERR_EMPTY_RESPONSE",
    what: (h) => `${h} closed the connection or stopped answering.`,
    look: "The connection opened, then the path broke before the page arrived.",
  },
};

type View = { page: BrowserPage } | { failed: string } | null;

function hostOf(url: string): string {
  try {
    return new URL(url).host;
  } catch {
    return url;
  }
}

export function WebBrowser({ sessionId, deviceId, onLoaded }: {
  sessionId: string;
  deviceId: string;
  /** A page was opened: the packet trace has new events. */
  onLoaded: () => void;
}) {
  const ids = useId();
  const [address, setAddress] = useState("");
  const [visited, setVisited] = useState<string[]>([]);
  const [at, setAt] = useState(-1);
  const [loading, setLoading] = useState(false);
  const [view, setView] = useState<View>(null);
  const latest = useRef(0);

  const load = useCallback(async (url: string): Promise<string> => {
    const request = ++latest.current;
    setLoading(true);
    let shown = url;
    try {
      const page = await browse(sessionId, deviceId, url);
      if (request !== latest.current) return shown;
      shown = page.url;
      setView({ page });
      onLoaded();
    } catch (err) {
      if (request !== latest.current) return shown;
      setView({ failed: (err as { error?: { message?: string } })?.error?.message ?? "Could not open the page." });
    }
    setAddress(shown);
    setLoading(false);
    return shown;
  }, [sessionId, deviceId, onLoaded]);

  /** Open a new address: what was ahead in the history is gone. */
  const open = useCallback((url: string) => {
    if (!url.trim()) return;
    setAddress(url);
    const position = at + 1;
    setVisited((v) => [...v.slice(0, position), url]);
    setAt(position);
    void load(url);
  }, [at, load]);

  const go = (position: number) => {
    setAt(position);
    setAddress(visited[position]);
    void load(visited[position]);
  };

  const page = view && "page" in view ? view.page : null;
  const title = useMemo(() => (page?.content_type === "text/html" ? pageTitle(page.text) : ""), [page]);

  return (
    <div className="flex h-full min-h-0 flex-col bg-surface text-xs">
      <form className="flex shrink-0 items-center gap-1 border-b border-line px-2 py-1"
        onSubmit={(e) => { e.preventDefault(); open(address); }}>
        <button type="button" aria-label="Back" title="Back" className={NAV} disabled={at <= 0 || loading}
          onClick={() => go(at - 1)}><ArrowLeft size={13} aria-hidden="true" /></button>
        <button type="button" aria-label="Forward" title="Forward" className={NAV}
          disabled={at >= visited.length - 1 || loading} onClick={() => go(at + 1)}>
          <ArrowRight size={13} aria-hidden="true" /></button>
        <button type="button" aria-label="Reload" title="Reload" className={NAV} disabled={at < 0 || loading}
          onClick={() => go(at)}><RotateCw size={13} aria-hidden="true" /></button>
        <label htmlFor={`${ids}-url`} className="sr-only">Web address</label>
        <input id={`${ids}-url`} value={address} onChange={(e) => setAddress(e.target.value)} spellCheck={false}
          autoComplete="off" autoCapitalize="none" maxLength={500} placeholder="http://www.lab.local/"
          className="min-w-0 flex-1 rounded border border-line bg-panel px-2 py-1 font-mono text-[12px] text-fg outline-none focus:border-accent" />
        <button type="submit" data-ripple disabled={loading || !address.trim()}
          className="rounded border border-accent px-2.5 py-1 font-semibold text-accent hover:bg-overlay disabled:opacity-40">
          {loading ? "Opening…" : "Open"}
        </button>
      </form>

      {page && !page.error && (
        <p className="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-0.5 border-b border-line px-3 py-1 text-fg-muted">
          {page.certificate ? (
            <span className="flex items-center gap-1 text-warn">
              <ShieldAlert size={12} aria-hidden="true" />
              Encrypted, but not trusted: self-signed certificate of {page.certificate}
            </span>
          ) : (
            <span className="flex items-center gap-1"><Unlock size={12} aria-hidden="true" /> Not secure</span>
          )}
          {title && <span className="truncate font-semibold text-fg">{title}</span>}
          <span className={"ml-auto font-mono " + (page.status >= 400 ? "text-danger" : "")}>
            {page.status} {page.reason}
          </span>
          <span className="font-mono">{page.address}</span>
        </p>
      )}

      <div aria-live="polite" className="sr-only">
        {loading ? "Opening the page" : page ? (page.error ? "The page could not be opened" : `Opened ${title || page.url}`) : ""}
      </div>
      <div className={"min-h-0 flex-1 " + (loading ? "opacity-60" : "")}>
        {view === null ? (
          <Message icon title="Web browser">
            Type the address of a web server in this lab. To set one up, open a Server&apos;s
            Services, then Web, and turn HTTP on.
          </Message>
        ) : "failed" in view ? (
          <Message title="That address can't be opened">{view.failed}</Message>
        ) : view.page.error ? (
          <Message title="This site can't be reached" code={ERRORS[view.page.error].code}>
            {ERRORS[view.page.error].what(hostOf(view.page.url))} {ERRORS[view.page.error].look}
          </Message>
        ) : view.page.content_type === "text/html" ? (
          <PageFrame page={view.page} onLink={open} />
        ) : (
          <pre className="h-full overflow-auto whitespace-pre-wrap break-words bg-panel p-3 font-mono text-[12px] text-fg">
            {view.page.text}
          </pre>
        )}
      </div>
    </div>
  );
}

function Message({ title, code, icon, children }: {
  title: string; code?: string; icon?: boolean; children: React.ReactNode;
}) {
  return (
    <div className="flex h-full flex-col items-center justify-center gap-1.5 overflow-auto p-6 text-center">
      {icon && <Globe size={20} aria-hidden="true" className="text-fg-subtle" />}
      <p className="text-sm font-semibold text-fg">{title}</p>
      <p className="max-w-prose text-fg-muted">{children}</p>
      {code && <p className="font-mono text-[11px] text-fg-subtle">{code}</p>}
    </div>
  );
}

function PageFrame({ page, onLink }: { page: BrowserPage; onLink: (url: string) => void }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const html = useMemo(() => safePage(page.text, page.styles), [page]);
  const follow = useRef(onLink);
  useEffect(() => { follow.current = onLink; }, [onLink]);

  // Links are opened here: the page itself can't go anywhere.
  function attach() {
    const doc = frame.current?.contentDocument;
    if (!doc) return;
    const activate = (e: Event) => {
      const el = (e.target as Element | null)?.closest?.("a, area");
      if (!el) return;
      e.preventDefault();
      const href = el.getAttribute(LINK);
      if (href === null) return;
      if (href.startsWith("#")) {
        const id = decodeURIComponentSafe(href.slice(1));
        const to = id ? doc.getElementById(id) ?? doc.getElementsByName(id)[0] : doc.documentElement;
        const scroller = doc.scrollingElement;
        // (scrollIntoView would also scroll the app around the frame.)
        if (to && scroller) scroller.scrollTop += to.getBoundingClientRect().top;
        return;
      }
      const url = linkTarget(href, page.url);
      if (url) follow.current(url);
    };
    doc.addEventListener("click", activate);
    doc.addEventListener("auxclick", activate);
    doc.addEventListener("keydown", (e) => { if (e.key === "Enter") activate(e); });
  }

  return (
    // A page without colours of its own is black on white, as in any browser.
    <iframe ref={frame} title={`Page ${page.url}`} sandbox="allow-same-origin" referrerPolicy="no-referrer"
      srcDoc={html} onLoad={attach} style={{ colorScheme: "light" }} className="h-full w-full border-0 bg-white" />
  );
}

function decodeURIComponentSafe(text: string): string {
  try {
    return decodeURIComponent(text);
  } catch {
    return text;
  }
}
