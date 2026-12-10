"use client";

/**
 * Pick a topic and watch the session type itself. Commands and output were
 * recorded from the simulator (scripts/record_landing.py).
 */

import { useEffect, useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { useInView, useMotion } from "./motion";
import recorded from "./recorded.json";

interface Line { prompt: string; input: string; output: string }
type Topic = keyof typeof recorded.consoles;

const TOPICS: { id: Topic; name: string; device: string }[] = [
  { id: "vlans", name: "VLANs and trunks", device: "SW1" },
  { id: "stp", name: "Spanning tree", device: "SW3" },
  { id: "etherchannel", name: "EtherChannel", device: "SW1" },
  { id: "ospf", name: "OSPF", device: "R2" },
  { id: "acl", name: "Access lists", device: "R1" },
  { id: "nat", name: "NAT and PAT", device: "R1" },
];
const length = (lines: Line[]) => lines.reduce((n, l) => n + l.input.length + 1, 0);

export function Consoles() {
  const { moving } = useMotion();
  const section = useRef<HTMLElement>(null);
  const screen = useRef<HTMLDivElement>(null);
  const inView = useInView(section, { margin: "-25% 0px" });
  const [topic, setTopic] = useState(0);
  const [typed, setTyped] = useState(0);      // keys pressed so far, Return included
  const [picked, setPicked] = useState(false);

  const lines = recorded.consoles[TOPICS[topic].id] as Line[];
  const total = length(lines);
  const shown = moving ? typed : total;

  useEffect(() => {
    if (!moving || !inView) return;
    if (typed < total) {
      const timer = window.setTimeout(() => setTyped(typed + 1), 26);
      return () => window.clearTimeout(timer);
    }
    if (picked) return;                       // the visitor is reading this one
    const timer = window.setTimeout(() => { setTopic((topic + 1) % TOPICS.length); setTyped(0); }, 4500);
    return () => window.clearTimeout(timer);
  }, [moving, inView, typed, total, topic, picked]);

  useEffect(() => {
    if (moving && screen.current) screen.current.scrollTop = screen.current.scrollHeight;
  }, [moving, shown]);

  const pick = (i: number) => { setPicked(true); setTopic(i); setTyped(0); };

  let left = shown;
  const rows: React.ReactNode[] = [];
  for (const [i, line] of lines.entries()) {
    if (left < 0 || (left === 0 && i > 0 && shown === total)) break;
    const done = left > line.input.length;
    rows.push(
      <div key={i}>
        <span className="text-console">{line.prompt} </span>
        <span className="text-white">{line.input.slice(0, left)}</span>
        {!done && <span className="land-caret" />}
        {done && line.output && <div className="text-screen-fg/80">{line.output}</div>}
      </div>,
    );
    if (!done) break;
    left -= line.input.length + 1;
  }
  if (shown >= total) {
    rows.push(<div key="end"><span className="text-console">{TOPICS[topic].device}# </span><span className="land-caret" /></div>);
  }

  return (
    <section ref={section} className="bg-ink text-white">
      <div className="mx-auto grid max-w-[1440px] gap-10 px-5 py-20 sm:px-8 lg:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] lg:py-28">
        <div className="min-w-0">
          <h2 className="text-lg font-semibold text-white">If you know IOS, you know this console</h2>
          <p className="mt-2 max-w-[46ch] text-base leading-relaxed text-screen-muted">
            Same modes, same abbreviations, Tab and ? where you expect them. Pick a topic to see a
            session recorded from the simulator.
          </p>
          <ul className="mt-8">
            {TOPICS.map((t, i) => (
              <li key={t.id}>
                <button type="button" data-ripple aria-pressed={i === topic} onClick={() => pick(i)}
                  className={cn("land-topic land-display block w-full rounded px-1 py-1.5 text-left text-[clamp(1.6rem,3.4vw,3rem)] leading-[1.08]",
                    i === topic ? "is-on text-console" : "text-screen-muted hover:text-white")}>
                  {t.name}
                </button>
              </li>
            ))}
          </ul>
        </div>

        <div className="min-w-0 self-center">
          <div className="land-console relative overflow-hidden rounded-lg border border-edge bg-terminal">
            <p className="flex h-10 items-center gap-2 border-b border-steel px-4 font-mono text-xs text-screen-muted">
              <span className="land-led" /> {TOPICS[topic].device} console
            </p>
            <div ref={screen} tabIndex={0} role="region" aria-label={`${TOPICS[topic].name}: example console session`}
              className="h-[26rem] overflow-auto whitespace-pre p-4 font-mono text-[0.72rem] leading-[1.55] sm:h-[32rem] sm:text-[0.8rem]">
              {rows}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
