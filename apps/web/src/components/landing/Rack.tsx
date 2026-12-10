"use client";

/**
 * The devices, drawn as front panels with the ports the simulator gives
 * them. Units slide into the rack as they come into view, then their port
 * lights go from amber to green.
 */

import { useRef } from "react";
import { cn } from "@/lib/utils";
import { Glyph, type GlyphKind } from "./Glyph";
import { useInView } from "./motion";

interface Unit {
  name: string; ports: string; use: string;
  /** Height in rack units, RJ45 ports (in rows of two) and SFP cages. */
  units: 1 | 2; copper: number; cages: number; stacked: boolean;
}
// Port counts: INTERFACE_CATALOG in services/api/apps/labs/services/simulation_adapter.py
const UNITS: Unit[] = [
  { name: "ASR 1001-X", ports: "6 x 1G, 2 x 10G", use: "WAN edge router", units: 1, copper: 0, cages: 8, stacked: true },
  { name: "ISR 4331", ports: "3 x 1G", use: "Branch router and phone system", units: 1, copper: 3, cages: 0, stacked: false },
  { name: "ISR 2911", ports: "3 x 1G", use: "The classic CCNA router", units: 2, copper: 3, cages: 0, stacked: false },
  { name: "Catalyst 9500", ports: "24 x 10G", use: "Core switch that routes", units: 1, copper: 0, cages: 24, stacked: true },
  { name: "Catalyst 9300-48P", ports: "48 x 1G, 8 x 10G", use: "Access switch that routes between VLANs", units: 1, copper: 48, cages: 8, stacked: true },
  { name: "Catalyst 2960", ports: "24 x 100M, 2 x 1G", use: "Layer 2 access switch", units: 1, copper: 24, cages: 2, stacked: true },
];
const OTHERS: { kind: GlyphKind; name: string }[] = [
  { kind: "pc", name: "PCs and laptops" },
  { kind: "server", name: "DHCP, DNS and syslog servers" },
  { kind: "phone", name: "IP phones you can call from" },
  { kind: "callserver", name: "A CUCM call server" },
  { kind: "cloud", name: "A simulated Internet" },
];

export function Rack() {
  return (
    <section className="overflow-hidden bg-surface">
      <div className="mx-auto max-w-[1440px] px-5 py-20 sm:px-8 lg:py-28">
        <h2 className="land-display max-w-[16ch] text-[clamp(2.2rem,6vw,5rem)] leading-[0.95] text-ink">
          A rack you don&apos;t have to buy
        </h2>
        <p className="mt-5 max-w-[56ch] text-lg leading-relaxed text-fg-muted">
          Each device has its own ports, boot messages and commands. Cable them together, then
          switch one off and on again to see what breaks.
        </p>
        <ul className="land-rack mt-12">
          {UNITS.map((u, i) => <RackUnit key={u.name} unit={u} seed={i} />)}
        </ul>
        <ul className="mt-12 flex flex-wrap gap-x-10 gap-y-5">
          {OTHERS.map((o) => (
            <li key={o.name} className="flex items-center gap-3 text-base font-medium text-ink">
              <Glyph kind={o.kind} className="h-10 w-10" /> {o.name}
            </li>
          ))}
        </ul>
      </div>
    </section>
  );
}

function RackUnit({ unit, seed }: { unit: Unit; seed: number }) {
  const ref = useRef<HTMLLIElement>(null);
  const seen = useInView(ref, { once: true, margin: "0px 0px -12% 0px" });
  const onScreen = useInView(ref);
  return (
    <li ref={ref} className={cn("land-unit grid lg:grid-cols-[minmax(0,8fr)_minmax(0,4fr)]", seen && "is-in", onScreen && "is-live")}>
      <div className="land-bay"><FrontPanel unit={unit} seed={seed} /></div>
      <div className="flex flex-col justify-center py-3 lg:py-0 lg:pl-8">
        <h3 className="text-lg font-bold leading-tight text-ink">{unit.name}</h3>
        <p className="text-sm text-fg-muted"><span className="font-mono text-ink">{unit.ports}</span> · {unit.use}</p>
      </div>
    </li>
  );
}

function FrontPanel({ unit, seed }: { unit: Unit; seed: number }) {
  const height = unit.units * 64;
  const rows = unit.stacked ? 2 : 1;
  const pitch = 22;
  const groups = [
    { n: unit.copper, cage: false, w: 18, h: 17 },
    { n: unit.cages, cage: true, w: 19, h: 14 },
  ].filter((g) => g.n > 0);
  const width = groups.reduce((w, g) => w + Math.ceil(g.n / rows) * pitch + Math.floor((Math.ceil(g.n / rows) - 1) / 6) * 8, 0)
    + (groups.length - 1) * 26;
  let x = 930 - width;
  let port = 0;

  return (
    <svg viewBox={`0 0 1000 ${height}`} className="land-panel block w-full" aria-hidden="true">
      <rect x="0" y="1" width="1000" height={height - 2} rx="3" fill="var(--rack-ink)" />
      <rect x="34" y="5" width="932" height={height - 10} rx="3" fill="var(--rack-steel)" />
      {[16, 984].map((cx) => [16, height - 16].map((cy) => (
        <circle key={`${cx}-${cy}`} cx={cx} cy={cy} r="5" fill="var(--rack-edge)" />
      )))}
      <text x="54" y="29" className="land-panel-name">{unit.name}</text>
      <circle cx="60" cy={height - 19} r="4" className="land-port-led is-power" />
      <text x="72" y={height - 15} className="land-panel-small">SYST</text>
      {unit.units === 2 && Array.from({ length: 26 }, (_, i) => (
        <rect key={i} x={240 + i * 16} y="22" width="8" height={height - 44} rx="4" fill="var(--rack-ink)" />
      ))}
      {groups.map((g, gi) => {
        const start = x;
        const columns = Math.ceil(g.n / rows);
        x += columns * pitch + Math.floor((columns - 1) / 6) * 8 + 26;
        return (
          <g key={gi}>
            {Array.from({ length: g.n }, (_, i) => {
              const column = Math.floor(i / rows);
              const px = start + column * pitch + Math.floor(column / 6) * 8;
              const py = rows === 2 ? 11 + (i % 2) * 23 : height / 2 - 8;
              const k = (port++ * 37 + seed * 53) % 100;
              return (
                <g key={i}>
                  <rect x={px} y={py} width={g.w} height={g.h} rx="1.5" fill="var(--rack-ink)" stroke="var(--rack-edge)" />
                  {!g.cage && <rect x={px + 5} y={py + g.h - 5} width={g.w - 10} height="5" fill="var(--rack-edge)" />}
                  <rect x={px + 1.5} y={py + 1.5} width="5" height="3.5" rx="1"
                    className={cn("land-port-led", k < 24 ? "is-dark" : k % 3 === 0 && "is-busy")}
                    style={{ "--boot": `${500 + k * 14}ms`, "--beat": `${700 + ((k * 61) % 1900)}ms` } as React.CSSProperties} />
                </g>
              );
            })}
          </g>
        );
      })}
    </svg>
  );
}
