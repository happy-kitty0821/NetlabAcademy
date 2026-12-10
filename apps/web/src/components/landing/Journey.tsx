"use client";

/**
 * One ping to 8.8.8.8 and back, driven by scrolling: the frame moves along
 * the cable while its headers change. The headers were recorded from the
 * simulator on each cable (scripts/record_landing.py).
 */

import { useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { GlyphTile, type GlyphKind } from "./Glyph";
import { useMotion, useScrollProgress } from "./motion";
import recorded from "./recorded.json";

const HOPS = recorded.journey;
const STOPS: { id: string; kind: GlyphKind; name: string; note: string }[] = [
  { id: "pc1", kind: "pc", name: "PC1", note: "VLAN 10" },
  { id: "sw1", kind: "switch", name: "SW1", note: "access, then trunk" },
  { id: "r1", kind: "router", name: "R1", note: "gateway and NAT" },
  { id: "internet", kind: "cloud", name: "Internet", note: "8.8.8.8" },
];
/** Where each hop starts and ends, as positions in STOPS. */
const LEGS = [[0, 1], [1, 2], [2, 3], [3, 2], [2, 1], [1, 0]];
const STORY = [
  ["PC1 sends it to the gateway.", "The IP address is Google's, but the MAC address is R1's. PC1 can't reach 8.8.8.8 itself, so it hands the frame to its default gateway."],
  ["SW1 adds a VLAN tag.", "The cable to R1 is a trunk that carries several VLANs. Four extra bytes tell R1 that this frame belongs to VLAN 10."],
  ["R1 rewrites nearly everything.", "The tag comes off, the TTL drops by one, both MAC addresses are new, and NAT swaps PC1's private address for R1's public one."],
  ["8.8.8.8 answers R1.", "203.0.113.2 is the only address it has ever seen. It has no idea PC1 exists."],
  ["R1 finds PC1 in its NAT table.", "The destination turns back into 192.168.10.10, and the frame gets its VLAN tag again for the trunk."],
  ["SW1 takes the tag off.", "PC1 gets an ordinary frame from 8.8.8.8 and prints one line of ping output."],
];
const at = (stop: number) => 10 + (80 / (STOPS.length - 1)) * stop;

export function Journey() {
  const { reduced } = useMotion();
  const section = useRef<HTMLElement>(null);
  const frame = useRef<HTMLDivElement>(null);
  const [step, setStep] = useState(0);

  useScrollProgress(section, (p) => {
    const f = Math.min(p * LEGS.length, LEGS.length - 0.001);
    const now = Math.floor(f);
    const t = reduced ? 0.5 : Math.min(1, (f - now) / 0.8);
    const eased = t * t * (3 - 2 * t);
    const [a, b] = LEGS[now];
    if (frame.current) frame.current.style.left = `${at(a) + (at(b) - at(a)) * eased}%`;
    setStep(now);
  });

  const hop = HOPS[step], previous = HOPS[step - 1];
  const fields = [
    { key: "dstMac", label: "To MAC", value: hop.dstMac, grow: 5 },
    { key: "srcMac", label: "From MAC", value: hop.srcMac, grow: 5 },
    { key: "vlan", label: "802.1Q", value: hop.vlan ? `VLAN ${hop.vlan}` : "", grow: 2.4 },
    { key: "src", label: "From IP", value: hop.src, grow: 4.2 },
    { key: "dst", label: "To IP", value: hop.dst, grow: 4.2 },
    { key: "ttl", label: "TTL", value: String(hop.ttl), grow: 1.4 },
    { key: "icmp", label: "ICMP", value: hop.icmp, grow: 3.6 },
  ] as const;

  return (
    <section ref={section} className="land-journey relative h-[460vh] bg-panel">
      <div className="sticky top-0 flex h-svh flex-col justify-center gap-[clamp(1rem,4svh,3.5rem)] overflow-hidden py-6">
        <h2 className="land-display mx-auto w-full max-w-[1440px] px-5 text-[clamp(1.9rem,min(6vw,10svh),5.4rem)] leading-[0.98] text-ink sm:px-8">
          Follow one ping to 8.8.8.8 and back
        </h2>

        <div className="land-scene relative h-36 shrink-0 sm:h-52" aria-hidden="true">
          <div className="land-trunk absolute inset-x-0 top-1/2" />
          {STOPS.map((s, i) => (
            <div key={s.id} className="absolute top-1/2 -translate-x-1/2 -translate-y-1/2" style={{ left: `${at(i)}%` }}>
              <svg viewBox="-34 -34 68 68" className={cn("land-stop h-14 w-14 sm:h-24 sm:w-24 xl:h-32 xl:w-32", LEGS[step].includes(i) && "is-on")}>
                <GlyphTile kind={s.kind} tile={LEGS[step].includes(i) ? "var(--rack-ink)" : "var(--text-inverse)"}
                  lines={LEGS[step].includes(i) ? "var(--cable-yellow)" : "var(--rack-ink)"} />
              </svg>
              <p className="absolute left-1/2 top-full mt-1 -translate-x-1/2 whitespace-nowrap text-center text-sm font-bold leading-tight text-ink">
                {s.name}<span className="hidden font-normal text-fg-muted sm:block">{s.note}</span>
              </p>
            </div>
          ))}
          <div ref={frame} className={cn("land-frame absolute top-1/2", hop.vlan && "is-tagged", step > 2 && "is-back")}
            style={{ left: `${at(0)}%` }}>
            <span /><i /><span />
          </div>
        </div>

        <div className="mx-auto w-full max-w-[1440px] px-5 sm:px-8">
          <div className="land-headers flex flex-wrap border-2 border-ink lg:flex-nowrap">
            {fields.map((f) => {
              const changed = !!previous && String(previous[f.key] ?? "") !== String(hop[f.key] ?? "");
              return (
                <div key={f.key} data-empty={f.value === "" || undefined} style={{ "--grow": f.grow } as React.CSSProperties}
                  className={cn("land-field", changed && "is-changed")}>
                  <p className="text-xs text-fg-muted">{f.label}</p>
                  <p className="whitespace-nowrap font-mono text-[0.8rem] font-semibold text-ink xl:text-[1.1rem]">
                    <Flaps text={f.value} />
                  </p>
                </div>
              );
            })}
          </div>
          <div className="land-story mt-[clamp(0.75rem,3svh,2rem)] grid min-h-[8.5rem] gap-x-10 gap-y-1 md:grid-cols-[minmax(0,5fr)_minmax(0,7fr)] md:min-h-[6rem]">
            <p key={`h${step}`} className="land-swap text-xl font-bold leading-tight text-ink sm:text-3xl">{STORY[step][0]}</p>
            <p key={`p${step}`} className="land-swap max-w-[60ch] text-base leading-relaxed text-fg-muted sm:text-lg">{STORY[step][1]}</p>
          </div>
        </div>
      </div>
    </section>
  );
}

/** Text that flips like a departure board, only where a character changed. */
function Flaps({ text }: { text: string }) {
  return (
    <>
      <span className="sr-only">{text}</span>
      <span aria-hidden="true">
        {[...text].map((c, i) => (
          <span key={`${i}${c}`} className="land-flap" style={{ animationDelay: `${i * 14}ms` }}>{c === " " ? "\u00a0" : c}</span>
        ))}
      </span>
    </>
  );
}
