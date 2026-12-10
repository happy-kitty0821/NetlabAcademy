"use client";

/**
 * The hero: four OSPF routers on real-feeling cables. Cutting a cable sends
 * the ping another way, or nowhere. The paths of all 32 combinations and the
 * log lines were recorded from the simulator (scripts/record_landing.py).
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { Cable, Pause, Play, Scissors } from "lucide-react";
import { cn } from "@/lib/utils";
import { AccountLinks } from "./Links";
import { GlyphTile, type GlyphKind } from "./Glyph";
import { useInView, useMotion } from "./motion";
import recorded from "./recorded.json";
import { Rope } from "./rope";

type Path = string[] | null;
interface LogLine { device: string; text: string }

const CABLES = recorded.reroute.cables;
const PATHS = recorded.reroute.paths as Record<string, Path>;
const LOGS = recorded.reroute.logs as Record<string, { cut: LogLine[]; repair: LogLine[] }>;
/** How long the routers take to agree on a new path, in ms. */
const CONVERGE = 900;

interface Layout {
  width: number; height: number; tile: number;
  spots: Record<string, { x: number; y: number }>;
}
const WIDE: Layout = {
  width: 920, height: 600, tile: 74,
  spots: { pc1: { x: 60, y: 250 }, r1: { x: 235, y: 250 }, r2: { x: 455, y: 70 }, r3: { x: 505, y: 440 },
    r4: { x: 705, y: 235 }, pc2: { x: 860, y: 290 } },
};
const TALL: Layout = {
  width: 400, height: 640, tile: 62,
  spots: { pc1: { x: 72, y: 46 }, r1: { x: 190, y: 130 }, r2: { x: 70, y: 285 }, r3: { x: 330, y: 300 },
    r4: { x: 205, y: 455 }, pc2: { x: 325, y: 565 } },
};
const DEVICES: { id: string; kind: GlyphKind; name: string }[] = [
  { id: "pc1", kind: "pc", name: "PC1" }, { id: "r1", kind: "router", name: "R1" },
  { id: "r2", kind: "router", name: "R2" }, { id: "r3", kind: "router", name: "R3" },
  { id: "r4", kind: "router", name: "R4" }, { id: "pc2", kind: "pc", name: "PC2" },
];
const ACCESS = [{ id: "pc1-r1", a: "pc1", b: "r1" }, { id: "r4-pc2", a: "r4", b: "pc2" }];

const linkOf = (a: string, b: string) =>
  [...CABLES, ...ACCESS].find((c) => (c.a === a && c.b === b) || (c.a === b && c.b === a))!;

export function Reroute() {
  const { moving, reduced, paused, setPaused } = useMotion();
  const [cuts, setCuts] = useState<string[]>([]);
  const [route, setRoute] = useState<Path>(PATHS["0"]);
  const [log, setLog] = useState<(LogLine & { key: number })[]>([]);
  const [marks, setMarks] = useState("");
  const touched = useRef(false);
  const queue = useRef<LogLine[]>([]);
  const key = useRef(0);
  const section = useRef<HTMLElement>(null);
  const inView = useInView(section);

  const toggle = useCallback((id: string) => {
    setCuts((now) => {
      const cut = !now.includes(id);
      return cut ? [...now, id] : now.filter((c) => c !== id);
    });
  }, []);

  // Log lines and the new path follow a change.
  const before = useRef<string[]>([]);
  useEffect(() => {
    for (const { id } of CABLES) {
      const was = before.current.includes(id), is = cuts.includes(id);
      if (was !== is) queue.current.push(...LOGS[id][is ? "cut" : "repair"]);
    }
    before.current = cuts;
    const mask = CABLES.reduce((m, c, i) => (cuts.includes(c.id) ? m | (1 << i) : m), 0);
    const timer = window.setTimeout(() => setRoute(PATHS[mask]), CONVERGE);
    return () => window.clearTimeout(timer);
  }, [cuts]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      const line = queue.current.shift();
      if (line) setLog((now) => [...now.slice(-7), { ...line, key: key.current++ }]);
    }, 90);
    return () => window.clearInterval(timer);
  }, []);

  // Until someone touches it, the network cuts and mends a cable by itself.
  useEffect(() => {
    if (!moving || !inView) return;
    const script = ["r1-r2", "r1-r2", "r2-r4", "r2-r4"];
    let step = 0;
    const timer = window.setInterval(() => {
      if (touched.current) { window.clearInterval(timer); return; }
      toggle(script[step++ % script.length]);
    }, 5200);
    return () => window.clearInterval(timer);
  }, [moving, inView, toggle]);

  const onToggle = (id: string) => { touched.current = true; toggle(id); };
  const onPing = useCallback((ok: boolean) => setMarks((m) => (m + (ok ? "!" : ".")).slice(-48)), []);
  const names = route?.map((id) => id.toUpperCase()).join(" → ");

  return (
    <section ref={section} className="relative -mt-px overflow-hidden bg-cable text-ink">
      <div className="mx-auto grid max-w-[1440px] gap-x-6 px-5 pb-6 pt-8 sm:px-8 lg:min-h-[calc(100svh-15rem)] lg:grid-cols-[minmax(0,5fr)_minmax(0,8fr)] lg:items-center lg:pt-2">
        <div className="relative z-10">
          <h1 className="land-display land-stretch text-ink text-[clamp(3.4rem,15vw,5.5rem)] leading-[0.9] lg:text-[clamp(4rem,7.4vw,7.4rem)]">
            Cut a <br />
            <span className={cn("land-slice", cuts.length > 0 && "is-cut")}>
              <span className="sr-only">cable.</span>
              <span aria-hidden="true">cable.</span>
              <span aria-hidden="true">cable.</span>
            </span>
          </h1>
          <p className="mt-6 max-w-[34rem] text-lg leading-relaxed">
            PC1 is pinging PC2 over four OSPF routers. Take a cable away and they work out another path,
            for as long as there is one.
          </p>
          <p className="mt-3 max-w-[34rem] text-lg leading-relaxed">
            In NetLab Academy you build networks like this in your browser, configure them from an
            IOS-style console and see where every packet went.
          </p>
          <div className="mt-7"><AccountLinks /></div>
        </div>

        <div className="mt-6 lg:mt-0" onPointerEnter={() => { touched.current = true; }} onFocus={() => { touched.current = true; }}>
          <Network layout={WIDE} cuts={cuts} route={route} onToggle={onToggle} onPing={onPing} className="hidden sm:block" />
          <Network layout={TALL} cuts={cuts} route={route} onToggle={onToggle} onPing={onPing} className="mx-auto max-w-[26rem] sm:hidden" />
        </div>
      </div>

      <div className="relative z-10 bg-terminal text-screen-fg">
        <div className="mx-auto grid max-w-[1440px] gap-x-10 gap-y-4 px-5 py-5 font-mono text-xs leading-5 sm:px-8 lg:grid-cols-[minmax(0,5fr)_minmax(0,8fr)]">
          <div>
            <p className="text-console">PC1&gt; ping 10.4.0.10</p>
            <p aria-hidden="true" className="h-5 overflow-hidden whitespace-nowrap tracking-[0.12em]">
              {[...marks].map((m, i) => <span key={i} className={m === "!" ? "text-screen-ok" : "text-screen-danger"}>{m}</span>)}
            </p>
            <p role="status" className="mt-2 min-h-5">
              {names ?? "No path left. R1 has no route to PC2."}
            </p>
            <div className="mt-3 flex flex-wrap gap-2">
              <button type="button" data-ripple disabled={!cuts.length}
                onClick={() => { touched.current = true; setCuts([]); }}
                className="inline-flex min-h-9 items-center gap-2 rounded border border-screen-line px-3 hover:border-console disabled:opacity-40">
                <Cable size={14} aria-hidden="true" /> Reconnect all
              </button>
              {!reduced && (
                <button type="button" data-ripple onClick={() => setPaused(!paused)}
                  className="inline-flex min-h-9 items-center gap-2 rounded border border-screen-line px-3 hover:border-console">
                  {paused ? <Play size={14} aria-hidden="true" /> : <Pause size={14} aria-hidden="true" />}
                  {paused ? "Play motion" : "Pause motion"}
                </button>
              )}
            </div>
          </div>
          <div className="flex h-40 flex-col justify-end overflow-hidden" aria-label="Router log">
            {log.length === 0 && <p className="text-screen-muted">The routers&apos; log appears here when a cable changes.</p>}
            {log.map((l) => (
              <p key={l.key} className="land-log truncate" title={l.text}>
                <span className="text-cable">{l.device}</span>{" "}
                <span className={/down|DOWN/.test(l.text) ? "text-screen-fg" : "text-screen-ok"}>{l.text}</span>
              </p>
            ))}
          </div>
        </div>
      </div>
    </section>
  );
}

interface Packet { path: string[]; leg: number; t: number; back: boolean }

function Network({ layout, cuts, route, onToggle, onPing, className }: {
  layout: Layout; cuts: string[]; route: Path; className?: string;
  onToggle: (id: string) => void; onPing: (ok: boolean) => void;
}) {
  const { moving } = useMotion();
  const box = useRef<HTMLDivElement>(null);
  const svg = useRef<SVGSVGElement>(null);
  const packetEl = useRef<SVGGElement>(null);
  const burstEl = useRef<SVGGElement>(null);
  const inView = useInView(box);
  const [ropes] = useState(() => makeRopes(layout));
  const [middles] = useState(() => new Map([...ropes].map(([id, r]) => [id, r.at(0.5)])));
  const live = useRef({ route });

  useEffect(() => { live.current.route = route; }, [route]);

  const draw = useCallback(() => {
    const root = svg.current;
    if (!root) return;
    for (const [id, rope] of ropes) {
      const d = rope.path();
      root.querySelectorAll(`[data-rope="${id}"]`).forEach((p) => p.setAttribute("d", d));
      const ends = rope.ends();
      root.querySelectorAll<SVGGElement>(`[data-end^="${id}:"]`).forEach((g, i) => {
        g.setAttribute("transform", `translate(${ends[i].x} ${ends[i].y}) rotate(${ends[i].angle})`);
        g.style.visibility = rope.cut ? "visible" : "hidden";
      });
    }
  }, [ropes]);

  useEffect(() => {
    for (const { id } of CABLES) ropes.get(id)!.setCut(cuts.includes(id));
    if (!moving) { ropes.forEach((r) => r.settle()); draw(); }
  }, [cuts, ropes, moving, draw]);

  // Cables swing and one ping at a time runs, while this drawing is on screen.
  useEffect(() => {
    if (!moving || !inView) return;
    let frame = 0, last = performance.now(), behind = 0, wait = 300;
    let packet: Packet | null = null;

    const pulse = (id: string) => svg.current?.querySelector(`[data-device="${id}"]`)?.animate(
      [{ transform: "scale(1)" }, { transform: "scale(1.16)" }, { transform: "scale(1)" }],
      { duration: 320, easing: "cubic-bezier(0.2, 0, 0, 1)" });
    const finish = (ok: boolean, at?: { x: number; y: number }) => {
      onPing(ok);
      packet = null;
      wait = ok ? 260 : 700;
      if (at && burstEl.current) {
        burstEl.current.setAttribute("transform", `translate(${at.x} ${at.y})`);
        burstEl.current.firstElementChild?.animate(
          [{ transform: "scale(0.2)", opacity: 1 }, { transform: "scale(1.5)", opacity: 0 }],
          { duration: 520, easing: "cubic-bezier(0.1, 0.7, 0.2, 1)" });
      }
    };

    const move = (ms: number) => {
      if (!packet) {
        wait -= ms;
        if (wait > 0) return;
        packet = { path: live.current.route ?? ["pc1", "r1"], leg: 0, t: 0, back: false };
        pulse("pc1");
      }
      const from = packet.path[packet.leg], to = packet.path[packet.leg + 1];
      const link = linkOf(from, to), rope = ropes.get(link.id)!;
      const at = rope.at(link.a === from ? packet.t : 1 - packet.t);
      if (rope.cut) { finish(false, at); return; }
      packet.t += (ms * 0.62) / Math.max(90, Math.hypot(rope.b.x - rope.a.x, rope.b.y - rope.a.y));
      if (packet.t < 1) return;
      pulse(to);
      packet.leg += 1;
      packet.t = 0;
      if (packet.leg < packet.path.length - 1) {
        // A router whose next cable is gone uses the new path, if it is on it.
        const next = linkOf(to, packet.path[packet.leg + 1]);
        const now = live.current.route && (packet.back ? [...live.current.route].reverse() : live.current.route);
        if (ropes.get(next.id)!.cut && now?.includes(to)) packet = { ...packet, path: now, leg: now.indexOf(to) };
      } else if (to === "pc2") {
        packet = { path: [...packet.path].reverse(), leg: 0, t: 0, back: true };
      } else if (to === "pc1") finish(true);
      else finish(false, layout.spots[to]);
    };

    const loop = (now: number) => {
      const ms = Math.min(50, now - last);
      last = now;
      behind += ms;
      while (behind >= 16) { ropes.forEach((r) => r.step()); behind -= 16; }
      move(ms);
      draw();
      const g = packetEl.current;
      if (g) {
        if (packet) {
          const link = linkOf(packet.path[packet.leg], packet.path[packet.leg + 1]);
          const p = ropes.get(link.id)!.at(link.a === packet.path[packet.leg] ? packet.t : 1 - packet.t);
          g.setAttribute("transform", `translate(${p.x} ${p.y})`);
          g.dataset.back = String(packet.back);
        }
        g.style.visibility = packet ? "visible" : "hidden";
      }
      frame = requestAnimationFrame(loop);
    };
    frame = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(frame);
  }, [moving, inView, ropes, draw, layout, onPing]);

  const pointer = useRef<{ x: number; y: number } | null>(null);
  const onPointerMove = (e: React.PointerEvent) => {
    const rect = svg.current?.getBoundingClientRect();
    if (!rect || !moving) return;
    const k = layout.width / rect.width;
    const at = { x: (e.clientX - rect.left) * k, y: (e.clientY - rect.top) * k };
    const was = pointer.current;
    if (was) ropes.forEach((r) => r.brush(at.x, at.y, at.x - was.x, at.y - was.y));
    pointer.current = at;
  };

  const used = new Set(route?.slice(1).map((id, i) => linkOf(route[i], id).id));
  const pct = (n: number, of: number) => `${(n / of) * 100}%`;

  return (
    <div ref={box} className={cn("relative", className)} onPointerMove={onPointerMove}
      onPointerLeave={() => { pointer.current = null; }}>
      <svg ref={svg} viewBox={`0 0 ${layout.width} ${layout.height}`} className="block w-full overflow-visible" aria-hidden="true">
        {[...ropes].map(([id, rope]) => (
          <g key={id}>
            <path data-rope={id} d={rope.path()} className="land-cable-edge" />
            <path data-rope={id} d={rope.path()} className={cn("land-cable-core", used.has(id) && !cuts.includes(id) && "is-used")} />
            {[0, 1].map((i) => (
              <g key={i} data-end={`${id}:${i}`} style={{ visibility: "hidden" }} strokeWidth="3" strokeLinecap="round">
                <path d="M0 -3 L13 -9" stroke="var(--status-error)" />
                <path d="M0 -1 L16 -3" stroke="var(--accent-primary)" />
                <path d="M0 1 L16 4" stroke="var(--status-success)" />
                <path d="M0 3 L12 10" stroke="var(--text-inverse)" />
              </g>
            ))}
          </g>
        ))}
        {DEVICES.map(({ id, kind, name }) => {
          const { x, y } = layout.spots[id];
          const on = !route ? id === "pc1" || id === "r1" : route.includes(id);
          return (
            <g key={id} transform={`translate(${x} ${y})`}>
              <g data-device={id}>
                <GlyphTile kind={kind} size={layout.tile}
                  tile={on ? "var(--rack-ink)" : "var(--text-inverse)"} lines={on ? "var(--cable-yellow)" : "var(--rack-ink)"} />
              </g>
              <text y={-layout.tile / 2 - 10} textAnchor="middle" className="land-device-name">{name}</text>
            </g>
          );
        })}
        <g ref={packetEl} className="land-packet" style={{ visibility: "hidden" }}><circle r="12" /></g>
        <g ref={burstEl}>
          <g opacity="0" stroke="var(--status-error)" strokeWidth="6" strokeLinecap="round">
            {Array.from({ length: 8 }, (_, i) => <path key={i} d="M22 0 H40" transform={`rotate(${i * 45})`} />)}
          </g>
        </g>
      </svg>

      {CABLES.map((c) => {
        const { x, y } = middles.get(c.id)!;
        const cut = cuts.includes(c.id);
        const ends = `${c.a.toUpperCase()} and ${c.b.toUpperCase()}`;
        return (
          <button key={c.id} type="button" data-ripple onClick={() => onToggle(c.id)}
            aria-label={cut ? `Reconnect the cable between ${ends}` : `Cut the cable between ${ends} (OSPF cost ${c.cost})`}
            style={{ left: pct(x, layout.width), top: pct(y, layout.height), position: "absolute" }}
            className={cn("land-snip flex h-11 items-center gap-1.5 rounded-full border-[3px] border-ink px-3 font-mono text-xs font-bold",
              cut ? "bg-danger text-white" : "bg-white text-ink")}>
            {cut ? <Cable size={16} aria-hidden="true" /> : <Scissors size={16} aria-hidden="true" />}
            <span>{cut ? "down" : c.cost}</span>
          </button>
        );
      })}
    </div>
  );
}

function makeRopes({ spots, height }: Layout): Map<string, Rope> {
  const ropes = new Map<string, Rope>();
  for (const { id, a, b } of [...ACCESS, ...CABLES]) {
    const upright = Math.abs(spots[a].x - spots[b].x) < 90;
    const rope = new Rope(spots[a], spots[b], upright ? 1.01 : 1.045, height - 12);
    rope.settle();
    ropes.set(id, rope);
  }
  return ropes;
}
