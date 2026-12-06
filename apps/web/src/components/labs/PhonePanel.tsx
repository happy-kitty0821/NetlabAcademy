"use client";

/**
 * PhonePanel — an IP phone you can use: its screen (line, registration,
 * the call and its timer), soft keys, a keypad and the handset.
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
  BellRing, CornerDownLeft, Phone, PhoneCall, PhoneIncoming, PhoneOff, Redo2, Signal,
} from "lucide-react";
import { phoneAction, type PhoneAction, type PhoneScreen } from "@/lib/simulation-api";

const KEYS: [string, string][] = [
  ["1", ""], ["2", "ABC"], ["3", "DEF"],
  ["4", "GHI"], ["5", "JKL"], ["6", "MNO"],
  ["7", "PQRS"], ["8", "TUV"], ["9", "WXYZ"],
  ["*", ""], ["0", "+"], ["#", ""],
];

/** Seconds as a call timer: 0:07, 12:45, 1:02:03. */
function clock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60;
  const mm = h ? String(m).padStart(2, "0") : String(m);
  return `${h ? `${h}:` : ""}${mm}:${String(r).padStart(2, "0")}`;
}

function who(number: string, name: string): string {
  return name ? `${name} (${number})` : number;
}

/** The registration in a word, with a tone for its dot. */
function service(p: PhoneScreen): { label: string; tone: string } {
  switch (p.registration) {
    case "registered": return { label: "Registered", tone: "bg-ok" };
    case "registering": return { label: "Registering", tone: "bg-warn" };
    case "tftp": return { label: "Getting config", tone: "bg-warn" };
    case "rejected": return { label: "Rejected", tone: "bg-danger" };
    case "no tftp": return { label: "No call server", tone: "bg-danger" };
    default: return { label: "No network", tone: "bg-fg-subtle" };
  }
}

export function PhonePanel({ sessionId, deviceId, live }: {
  sessionId: string; deviceId: string; live: PhoneScreen | undefined;
}) {
  // The screen: the live state, or a key press's answer until the next one.
  const [screen, setScreen] = useState<PhoneScreen | undefined>(live);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [now, setNow] = useState(() => Date.now());
  // When this call connected (browser clock), for the timer.
  const connectedAt = useRef<{ call: number; at: number } | null>(null);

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
  const line = p.lines[0];
  const svc = service(p);
  const handsetUp = p.state !== "onhook";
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

  // Soft keys under the screen, by what the phone is doing.
  const soft: { label: string; icon: React.ElementType; body: PhoneAction; tone?: "ok" | "danger";
    disabled?: boolean }[] = [];
  if (p.state === "onhook") {
    soft.push({ label: "New call", icon: Phone, body: { action: "offhook" }, disabled: !registered });
    soft.push({ label: "Redial", icon: Redo2, body: { action: "redial" },
      disabled: !registered || !p.last_dialled });
  } else if (p.state === "ringing") {
    soft.push({ label: "Answer", icon: PhoneIncoming, body: { action: "answer" }, tone: "ok" });
    soft.push({ label: "Decline", icon: PhoneOff, body: { action: "onhook" }, tone: "danger" });
  } else {
    if ((p.state === "offhook" || p.state === "dialing") && !p.dialled) {
      soft.push({ label: "Redial", icon: Redo2, body: { action: "redial" }, disabled: !p.last_dialled });
    }
    soft.push({ label: "End call", icon: PhoneOff, body: { action: "onhook" }, tone: "danger" });
  }

  const seconds = inCall && connectedAt.current ? (now - connectedAt.current.at) / 1000 : 0;
  const noVoice = inCall && seconds > 3 && p.rtp_received === 0;

  return (
    <div className="h-full overflow-auto bg-surface p-3 outline-none" tabIndex={0} onKeyDown={onKeyDown}
      aria-label={`IP phone ${line?.number ?? ""}`.trim()}>
      <div className="mx-auto flex max-w-3xl flex-wrap items-start justify-center gap-4">
        {/* Screen and soft keys */}
        <div className="flex w-full max-w-sm flex-col gap-2">
          <div className="overflow-hidden rounded-lg border border-line bg-panel">
            <div className="flex items-center justify-between gap-2 border-b border-line px-3 py-1.5 text-[11px]">
              <span className="truncate font-semibold text-fg">
                {line ? who(line.number, line.name) : "No line"}
              </span>
              <span className="flex shrink-0 items-center gap-1.5 text-fg-muted" title={p.registration_text}>
                <span className={`h-2 w-2 rounded-full ${svc.tone}`} aria-hidden="true" />
                {svc.label}
              </span>
            </div>
            <div className="flex min-h-[112px] flex-col items-center justify-center gap-1 px-3 py-3 text-center"
              aria-live="polite">
              <ScreenBody p={p} seconds={seconds} noVoice={noVoice} />
            </div>
          </div>
          <div className="grid grid-cols-2 gap-2">
            {soft.map((k) => (
              <button key={k.label} type="button" data-ripple disabled={busy || k.disabled}
                onClick={() => void send(k.body)}
                className={"flex items-center justify-center gap-1.5 rounded-md border px-2 py-2 text-xs font-medium " +
                  "transition-colors disabled:cursor-not-allowed disabled:opacity-50 " +
                  (k.tone === "ok" ? "border-ok bg-ok text-white hover:opacity-90"
                    : k.tone === "danger" ? "border-danger/30 bg-danger/10 text-danger hover:bg-danger/15"
                    : "border-line bg-panel text-fg hover:border-accent hover:text-accent")}>
                <k.icon size={14} aria-hidden="true" /> {k.label}
              </button>
            ))}
          </div>
          {error && <p className="text-xs text-danger">{error}</p>}
        </div>

        {/* Keypad and handset */}
        <div className="flex flex-col items-center gap-2">
          <div className="grid grid-cols-3 gap-1.5">
            {KEYS.map(([key, letters]) => (
              <button key={key} type="button" data-ripple disabled={busy || !canDial}
                onClick={() => void send({ action: "press", key })}
                aria-label={`Key ${key}`}
                className="flex h-11 w-14 flex-col items-center justify-center rounded-md border border-line bg-panel text-fg transition-colors hover:border-accent hover:text-accent disabled:cursor-not-allowed disabled:opacity-50">
                <span className="text-base font-semibold leading-none">{key}</span>
                <span className="mt-0.5 h-2.5 text-[8px] tracking-widest text-fg-subtle">{letters}</span>
              </button>
            ))}
          </div>
          <button type="button" data-ripple disabled={busy}
            onClick={() => void send({ action: p.state === "ringing" ? "answer" : handsetUp ? "onhook" : "offhook" })}
            aria-pressed={handsetUp}
            className={"flex w-full items-center justify-center gap-1.5 rounded-md border px-3 py-2 text-xs font-medium transition-colors disabled:opacity-50 " +
              (handsetUp && p.state !== "ringing"
                ? "border-danger/30 bg-danger/10 text-danger hover:bg-danger/15"
                : "border-line bg-panel text-fg hover:border-accent hover:text-accent")}>
            {handsetUp && p.state !== "ringing"
              ? <><PhoneOff size={14} aria-hidden="true" /> Hang up</>
              : <><Phone size={14} aria-hidden="true" /> Pick up</>}
          </button>
          <p className="flex items-center gap-1 text-[10px] text-fg-subtle">
            <CornerDownLeft size={10} aria-hidden="true" /> Type digits; Enter picks up, Esc hangs up
          </p>
        </div>
      </div>
    </div>
  );
}

function ScreenBody({ p, seconds, noVoice }: { p: PhoneScreen; seconds: number; noVoice: boolean }) {
  const other = who(p.remote_number, p.remote_name);
  switch (p.state) {
    case "ringing":
      return (
        <>
          <BellRing size={22} className="phone-ring text-accent" aria-hidden="true" />
          <p className="text-xs text-fg-muted">Incoming call</p>
          <p className="text-lg font-semibold text-fg">{other}</p>
        </>
      );
    case "ringback":
      return (
        <>
          <p className="text-xs text-fg-muted">Ringing…</p>
          <p className="text-lg font-semibold text-fg">{other}</p>
        </>
      );
    case "connected":
      return (
        <>
          <PhoneCall size={18} className="text-ok" aria-hidden="true" />
          <p className="text-lg font-semibold text-fg">{other}</p>
          <p className="font-mono text-sm text-fg">{clock(seconds)}</p>
          <p className={"flex items-center gap-1 text-[11px] " + (noVoice ? "text-warn" : "text-fg-subtle")}>
            <Signal size={11} aria-hidden="true" />
            {noVoice
              ? `No voice from ${p.peer ?? "the other phone"}: check the path between the phones`
              : `Voice: ${p.rtp_sent} sent · ${p.rtp_received} received`}
          </p>
        </>
      );
    case "offhook":
      return (
        <p className="text-sm text-fg-muted">
          {p.registration === "registered" ? "Waiting for dial tone…" : "No dial tone: not registered"}
        </p>
      );
    case "dialing":
      return (
        <>
          <p className="text-xs text-fg-muted">Enter number</p>
          <p className="min-h-[28px] font-mono text-2xl tracking-widest text-fg">{p.dialled || " "}</p>
        </>
      );
    case "failed":
      return (
        <>
          <p className="text-base font-semibold text-warn">{p.notice}</p>
          {p.remote_number && <p className="text-xs text-fg-muted">{p.remote_number}</p>}
          <p className="text-[11px] text-fg-subtle">Hang up to try again</p>
        </>
      );
    default:
      return (
        <>
          {p.notice
            ? <p className="text-sm font-medium text-fg">{p.notice}</p>
            : <p className="text-sm text-fg-muted">{p.registration === "registered" ? "Ready" : "Not registered"}</p>}
          <p className="max-w-xs text-[11px] text-fg-subtle">{p.registration_text}</p>
        </>
      );
  }
}
