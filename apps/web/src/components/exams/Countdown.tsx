"use client";

import { useEffect, useRef, useState } from "react";
import { Clock, Eye, EyeOff } from "lucide-react";
import { clockText } from "@/lib/exams-api";
import { useStoredFlag } from "@/lib/use-stored-flag";

/**
 * The time left in an exam, from what the server said; ``onEnd`` runs once, at
 * zero.  A student it distracts can hide it until the last five minutes.
 */
export function Countdown({ seconds, onEnd }: { seconds: number; onEnd: () => void }) {
  const [end] = useState(() => Date.now() + seconds * 1000);
  const [left, setLeft] = useState(seconds);
  const fired = useRef(false);
  const onEndRef = useRef(onEnd);
  useEffect(() => { onEndRef.current = onEnd; }, [onEnd]);

  useEffect(() => {
    const tick = () => {
      const now = Math.max(0, Math.ceil((end - Date.now()) / 1000));
      setLeft(now);
      if (now === 0 && !fired.current) {
        fired.current = true;
        onEndRef.current();
      }
    };
    const timer = setInterval(tick, 500);
    return () => clearInterval(timer);
  }, [end]);

  const low = left <= 60;
  const soon = left <= 300;
  const [hidden, setHidden] = useStoredFlag("netlab_exam_clock_hidden", false);
  const shown = soon || !hidden;
  return (
    <div className={"inline-flex items-center gap-1.5 rounded-lg border px-3 py-1.5 font-mono text-sm font-semibold tabular-nums " +
      (low ? "border-danger/40 bg-danger/10 text-danger" : soon ? "border-warn/40 bg-warn/10 text-warn" : "border-line bg-surface text-fg")}>
      <Clock size={14} aria-hidden="true" />
      {shown && <span role="timer" aria-label="Time left">{clockText(left)}</span>}
      {!soon && (
        <button type="button" onClick={() => setHidden(!hidden)} aria-label={hidden ? "Show the time left" : "Hide the time left"}
          title={hidden ? "Show the time left" : "Hide the time left (it comes back for the last five minutes)"}
          className="-mr-1 rounded p-0.5 text-fg-muted hover:bg-overlay hover:text-fg">
          {hidden ? <Eye size={13} aria-hidden="true" /> : <EyeOff size={13} aria-hidden="true" />}
        </button>
      )}
      {/* Said aloud at five minutes and at one, not every second. */}
      <span className="sr-only" aria-live="assertive">{low ? "One minute left" : soon ? "Five minutes left" : ""}</span>
    </div>
  );
}
