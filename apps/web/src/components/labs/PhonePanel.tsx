"use client";

/**
 * PhonePanel — an IP phone you can use, laid out like a desk phone: a
 * colour screen (status bar, line key, the call, soft-key labels), the soft
 * keys under it, a keypad and the handset key.
 *
 * Every key is a request to the running lab (POST .../phone/): the phone
 * sends what a real one would (Skinny to the call server, RTP to the other
 * phone) and the answer is the phone's new screen.  Between key presses
 * the screen follows the lab's live state, so a call arriving from another
 * phone rings here within a second.
 *
 * Typing works too while the panel has focus: digits, * and # dial, Enter
 * picks up or answers, Escape hangs up.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  BellRing, Phone, PhoneCall, PhoneIncoming, PhoneOff, PhoneOutgoing, Redo2, TriangleAlert,
} from "lucide-react";
import { phoneAction, type PhoneAction, type PhoneScreen } from "@/lib/simulation-api";

const KEYS: [string, string][] = [
  ["1", ""], ["2", "ABC"], ["3", "DEF"],
  ["4", "GHI"], ["5", "JKL"], ["6", "MNO"],
  ["7", "PQRS"], ["8", "TUV"], ["9", "WXYZ"],
  ["*", ""], ["0", "+"], ["#", ""],
];

/** The phone has four soft keys under its screen. */
const SOFT_KEYS = 4;

/** Seconds as a call timer: 0:07, 12:45, 1:02:03. */
function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const mm = h ? String(m).padStart(2, "0") : String(m);
  return `${h ? `${h}:` : ""}${mm}:${String(r).padStart(2, "0")}`;
}

/** Up to two initials for the caller's badge; "" when there is no name. */
function initials(name: string): string {
  return name.split(/\s+/).filter(Boolean).slice(0, 2).map((w) => w[0]!.toUpperCase()).join("");
}

/** The registration in a word, with a tone for its lamp. */
function service(p: PhoneScreen): { label: string; tone: string } {
  switch (p.registration) {
    case "registered": return { label: "Registered", tone: "bg-screen-ok" };
    case "registering": return { label: "Registering", tone: "bg-screen-warn" };
    case "tftp": return { label: "Getting config", tone: "bg-screen-warn" };
    case "rejected": return { label: "Rejected", tone: "bg-screen-danger" };
    case "no tftp": return { label: "No call server", tone: "bg-screen-danger" };
    default: return { label: "No network", tone: "bg-screen-muted" };
  }
}

type SoftKey = { label: string; icon: React.ElementType; body: PhoneAction; disabled?: boolean };

export function PhonePanel({ sessionId, deviceId, live, hostname }: {
  sessionId: string; deviceId: string; live: PhoneScreen | undefined; hostname?: string;
}) {
  // The screen: the live state, or a key press's answer until the next one.
  const [screen, setScreen] = useState<PhoneScreen | undefined>(live);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [now, setNow] = useState(() => Date.now());
  // When this call connected (browser clock), for the timer.
  const connectedAt = useRef<{ call: number; at: number } | null>(null);
  // The panel keeps keyboard focus when the key just pressed goes away
  // (Answer becomes End call), so Esc and the digits keep working.
  const rootRef = useRef<HTMLDivElement>(null);
  const refocus = useRef(false);
  useEffect(() => {
    if (!refocus.current || busy) return;
    refocus.current = false;
    const root = rootRef.current;
    if (root && !root.contains(document.activeElement)) root.focus({ preventScroll: true });
  });

  useEffect(() => { if (live) setScreen(live); }, [live]);

  const p = screen;
  const inCall = p?.state === "connected";
  if (p && inCall && connectedAt.current?.call !== p.call_id) {
    const elapsed = typeof p.connected_for === "number" ? p.connected_for * 1000 : 0;
    connectedAt.current = { call: p.call_id, at: Date.now() - elapsed };
  }
  if (p && !inCall) connectedAt.current = null;

  useEffect(() => {
    if (!inCall) return;
    const t = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(t);
  }, [inCall]);

  const send = useCallback(async (body: PhoneAction) => {
    setBusy(true);
    setError("");
    try {
      const res = await phoneAction(sessionId, deviceId, body);
      setScreen(res.phone);
    } catch (e) {
      setError(e instanceof Error ? e.message : "The phone did not answer.");
    } finally {
      setBusy(false);
      refocus.current = true;
    }
  }, [sessionId, deviceId]);

  if (!p) {
    return (
      <div className="flex h-full items-center justify-center p-6 text-xs text-fg-subtle">
        The phone is starting…
      </div>
    );
  }

  const registered = p.registration === "registered";
  const handsetUp = p.state !== "onhook";
  const ringing = p.state === "ringing";
  const canDial = p.state === "onhook" || p.state === "offhook" || p.state === "dialing";

  function onKeyDown(e: React.KeyboardEvent) {
    if (busy || e.altKey || e.ctrlKey || e.metaKey) return;
    if (/^[0-9*#]$/.test(e.key) && canDial) {
      e.preventDefault();
      void send({ action: "press", key: e.key });
    } else if (e.key === "Enter" && (p!.state === "onhook" || p!.state === "ringing")) {
      e.preventDefault();
      void send({ action: p!.state === "ringing" ? "answer" : "offhook" });
    } else if (e.key === "Escape" && handsetUp) {
      e.preventDefault();
      void send({ action: "onhook" });
    }
  }

  // The soft keys, by what the phone is doing (labels on the screen,
  // keys under it, as on a desk phone).
  const soft: SoftKey[] = [];
  if (p.state === "onhook") {
    soft.push({ label: "New call", icon: Phone, body: { action: "offhook" }, disabled: !registered });
    soft.push({ label: "Redial", icon: Redo2, body: { action: "redial" },
      disabled: !registered || !p.last_dialled });
  } else if (ringing) {
    soft.push({ label: "Answer", icon: PhoneIncoming, body: { action: "answer" } });
    soft.push({ label: "Decline", icon: PhoneOff, body: { action: "onhook" } });
  } else {
    if ((p.state === "offhook" || p.state === "dialing") && !p.dialled) {
      soft.push({ label: "Redial", icon: Redo2, body: { action: "redial" }, disabled: !p.last_dialled });
    }
    soft.push({ label: "End call", icon: PhoneOff, body: { action: "onhook" } });
  }
  const slots: (SoftKey | null)[] = [...soft, ...Array(SOFT_KEYS - soft.length).fill(null)];

  const seconds = inCall && connectedAt.current ? (now - connectedAt.current.at) / 1000 : 0;
  const noVoice = inCall && seconds > 3 && p.rtp_received === 0;
  const svc = service(p);

  // The handset key: answer a ringing call, else pick up or hang up.
  const handset = ringing
    ? { label: "Answer", icon: PhoneIncoming, body: { action: "answer" } as PhoneAction, tone: "ok" }
    : handsetUp
      ? { label: "Hang up", icon: PhoneOff, body: { action: "onhook" } as PhoneAction, tone: "danger" }
      : { label: "Pick up", icon: Phone, body: { action: "offhook" } as PhoneAction, tone: "ok" };

  return (
    <div className="h-full overflow-auto bg-surface p-3 outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-accent"
      ref={rootRef} tabIndex={0} onKeyDown={onKeyDown}
      aria-label={`IP phone ${p.lines[0]?.number ?? ""}`.trim()}>
      <div className="mx-auto flex w-fit max-w-full flex-wrap items-stretch justify-center gap-4 rounded-2xl border border-line bg-panel p-3 shadow-sm sm:p-4">

        {/* Screen and soft keys */}
        <div className="flex w-[440px] max-w-full flex-col gap-2">
          <div className="overflow-hidden rounded-lg border-4 border-fg bg-screen text-screen-fg">
            {/* Status bar */}
            <div className="flex items-center justify-between gap-2 border-b border-screen-line bg-screen-raised px-3 py-1 text-[11px]">
              <span className="truncate text-screen-muted">
                {hostname ? <span className="font-medium text-screen-fg">{hostname}</span> : "IP phone"}
                {p.call_server && <span> · CME {p.call_server}</span>}
              </span>
              <span className="flex shrink-0 items-center gap-1.5 text-screen-muted" title={p.registration_text}>
                <span className={`h-1.5 w-1.5 rounded-full ${svc.tone}`} aria-hidden="true" />
                {svc.label}
              </span>
            </div>

            <div className="flex min-h-[150px]">
              {/* Line keys */}
              <div className="flex w-[88px] shrink-0 flex-col gap-1 border-r border-screen-line p-1.5">
                {p.lines.length === 0 && (
                  <div className="rounded px-1.5 py-1 text-[10px] text-screen-muted">No line</div>
                )}
                {p.lines.slice(0, 4).map((line, i) => (
                  <LineKey key={line.number} number={line.number} name={line.name}
                    state={i === 0 ? p.state : "onhook"} />
                ))}
              </div>

              {/* The call */}
              <div className="flex min-w-0 flex-1 flex-col justify-center p-3" aria-live="polite">
                <ScreenBody p={p} seconds={seconds} noVoice={noVoice} />
              </div>
            </div>

            {/* Soft-key labels, above their keys */}
            <div className="grid grid-cols-4 border-t border-screen-line bg-screen-raised text-center text-[11px]">
              {slots.map((k, i) => (
                <span key={i} aria-hidden="true"
                  className={"truncate border-screen-line px-1 py-1 " + (i ? "border-l " : "") +
                    (!k ? "text-transparent" : k.disabled ? "text-screen-muted/60" : "text-screen-fg")}>
                  {k?.label ?? "·"}
                </span>
              ))}
            </div>
          </div>

          {/* Soft keys */}
          <div className="grid grid-cols-4 gap-2 px-1">
            {slots.map((k, i) => k ? (
              <button key={k.label} type="button" data-ripple disabled={busy || k.disabled}
                onClick={() => void send(k.body)} aria-label={k.label} title={k.label}
                className="flex h-7 items-center justify-center rounded-md border border-line bg-overlay text-fg-muted transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-40">
                <k.icon size={13} aria-hidden="true" />
              </button>
            ) : (
              <span key={i} className="h-7 rounded-md border border-line bg-overlay opacity-40" aria-hidden="true" />
            ))}
          </div>
          {error && <p className="px-1 text-xs text-danger" role="alert">{error}</p>}
        </div>

        {/* Keypad and handset */}
        <div className="flex w-[216px] flex-col items-stretch gap-2">
          <div className="grid grid-cols-3 gap-2">
            {KEYS.map(([key, letters]) => (
              <button key={key} type="button" data-ripple disabled={busy || !canDial}
                onClick={() => void send({ action: "press", key })}
                aria-label={`Key ${key}`}
                className="flex h-11 flex-col items-center justify-center rounded-xl border border-line bg-panel text-fg shadow-[0_1px_0_var(--surface-border)] transition-colors hover:border-accent hover:bg-accent-subtle active:translate-y-px disabled:cursor-not-allowed disabled:opacity-45 disabled:hover:border-line disabled:hover:bg-panel">
                <span className="text-[17px] font-medium leading-none">{key}</span>
                <span className="mt-0.5 h-2.5 text-[8px] font-medium tracking-[0.15em] text-fg-subtle">{letters}</span>
              </button>
            ))}
          </div>
          <button type="button" data-ripple disabled={busy}
            onClick={() => void send(handset.body)}
            aria-pressed={handsetUp && !ringing}
            className={"flex h-10 items-center justify-center gap-2 rounded-xl text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:opacity-50 " +
              (handset.tone === "ok" ? "bg-ok" : "bg-danger")}>
            <handset.icon size={16} aria-hidden="true" /> {handset.label}
          </button>
          <p className="text-center text-[10px] leading-tight text-fg-subtle">
            Type digits · <kbd className="font-sans">Enter</kbd> picks up · <kbd className="font-sans">Esc</kbd> hangs up
          </p>
        </div>
      </div>
    </div>
  );
}

/** A line key beside the screen: its lamp shows the line's state. */
function LineKey({ number, name, state }: { number: string; name: string; state: PhoneScreen["state"] }) {
  const lamp = state === "ringing" ? "bg-screen-warn phone-lamp"
    : state === "connected" ? "bg-screen-ok"
      : state === "onhook" ? "bg-screen-line" : "bg-screen-accent";
  const active = state !== "onhook";
  return (
    <div className={"flex items-center gap-1.5 rounded px-1.5 py-1 " + (active ? "bg-screen-raised" : "")}
      title={name ? `${name} (${number})` : number}>
      <span className={`h-2 w-1 shrink-0 rounded-sm ${lamp}`} aria-hidden="true" />
      <span className="min-w-0">
        <span className="block truncate font-mono text-[11px] leading-tight text-screen-fg">{number}</span>
        {name && <span className="block truncate text-[9px] leading-tight text-screen-muted">{name}</span>}
      </span>
    </div>
  );
}

/** The other party: a badge with initials (or an icon), name and number. */
function Party({ p, tone, icon: Icon }: { p: PhoneScreen; tone: string; icon: React.ElementType }) {
  const init = initials(p.remote_name);
  return (
    <div className="flex min-w-0 items-center gap-3">
      <span className={`flex h-10 w-10 shrink-0 items-center justify-center rounded-full border text-sm font-semibold ${tone}`}
        aria-hidden="true">
        {init || <Icon size={16} />}
      </span>
      <span className="min-w-0">
        <span className="block truncate text-base font-semibold leading-tight text-screen-fg">
          {p.remote_name || p.remote_number || "Unknown"}
        </span>
        {p.remote_name && <span className="block truncate font-mono text-xs text-screen-muted">{p.remote_number}</span>}
      </span>
    </div>
  );
}

function Caption({ children, tone = "text-screen-muted" }: { children: React.ReactNode; tone?: string }) {
  return <p className={`mb-2 flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wider ${tone}`}>{children}</p>;
}

function ScreenBody({ p, seconds, noVoice }: { p: PhoneScreen; seconds: number; noVoice: boolean }) {
  switch (p.state) {
    case "ringing":
      return (
        <>
          <Caption tone="text-screen-warn">
            <BellRing size={12} className="phone-ring" aria-hidden="true" /> Incoming call
          </Caption>
          <Party p={p} icon={PhoneIncoming} tone="border-screen-warn/60 bg-screen-warn/15 text-screen-warn" />
        </>
      );
    case "ringback":
      return (
        <>
          <Caption tone="text-screen-accent">
            <PhoneOutgoing size={12} aria-hidden="true" /> Ringing…
          </Caption>
          <Party p={p} icon={PhoneOutgoing} tone="border-screen-accent/60 bg-screen-accent/15 text-screen-accent" />
        </>
      );
    case "connected":
      return (
        <>
          <div className="mb-2 flex items-center justify-between gap-2">
            <Caption tone="text-screen-ok"><PhoneCall size={12} aria-hidden="true" /> Connected</Caption>
            <span className="mb-2 font-mono text-sm tabular-nums text-screen-fg">{clock(seconds)}</span>
          </div>
          <Party p={p} icon={PhoneCall} tone="border-screen-ok/60 bg-screen-ok/15 text-screen-ok" />
          <div className="mt-3 border-t border-screen-line pt-2 text-[11px]">
            {noVoice ? (
              <p className="flex items-start gap-1.5 text-screen-warn">
                <TriangleAlert size={12} className="mt-px shrink-0" aria-hidden="true" />
                No voice from {p.peer ?? "the other phone"}: check the path between the phones
              </p>
            ) : (
              <p className="flex flex-wrap gap-x-3 text-screen-muted">
                <span>Voice: {p.rtp_sent} sent · {p.rtp_received} received</span>
                {p.peer && <span className="font-mono">RTP {p.peer}</span>}
              </p>
            )}
          </div>
        </>
      );
    case "offhook":
      return (
        <p className="text-sm text-screen-muted">
          {p.registration === "registered" ? "Waiting for dial tone…" : "No dial tone: not registered"}
        </p>
      );
    case "dialing":
      return (
        <>
          <Caption>Enter number</Caption>
          <p className="min-h-[32px] truncate font-mono text-[26px] leading-none tracking-[0.12em] text-screen-fg">
            {p.dialled}<span className="ml-0.5 inline-block h-6 w-[2px] translate-y-0.5 animate-pulse bg-screen-accent align-middle" aria-hidden="true" />
          </p>
        </>
      );
    case "failed":
      return (
        <>
          <Caption tone="text-screen-danger"><TriangleAlert size={12} aria-hidden="true" /> Call failed</Caption>
          <p className="text-base font-semibold text-screen-fg">{p.notice}</p>
          {p.remote_number && <p className="font-mono text-xs text-screen-muted">{p.remote_number}</p>}
          <p className="mt-2 text-[11px] text-screen-muted">Hang up to try again</p>
        </>
      );
    default: {
      const line = p.lines[0];
      return (
        <>
          {p.registration === "registered" && line ? (
            <>
              <p className="truncate text-xl font-semibold leading-tight text-screen-fg">{line.name || `Line ${line.number}`}</p>
              <p className="font-mono text-sm text-screen-muted">Ext {line.number}</p>
            </>
          ) : (
            <>
              <p className="text-base font-semibold text-screen-fg">
                {p.registration === "registered" ? "No line assigned" : "Not registered"}
              </p>
              <p className="mt-1 max-w-xs text-[11px] leading-snug text-screen-muted">{p.registration_text}</p>
            </>
          )}
          {p.notice && (
            <p className="mt-3 self-start rounded border border-screen-line bg-screen-raised px-2 py-1 text-[11px] text-screen-fg">
              {p.notice}
            </p>
          )}
        </>
      );
    }
  }
}
