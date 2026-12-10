"use client";

/** The last section: scrolling pushes a plug into a port, and the link comes up. */

import { useRef, useState } from "react";
import { cn } from "@/lib/utils";
import { AccountLinks } from "./Links";
import { useMotion, useScrollProgress } from "./motion";

/** Where the plug starts and ends, in drawing units. */
const OUT = -260;
const IN = 84;

export function PlugIn() {
  const { reduced } = useMotion();
  const section = useRef<HTMLElement>(null);
  const plug = useRef<SVGGElement>(null);
  const [up, setUp] = useState(false);

  useScrollProgress(section, (p) => {
    const t = reduced ? 1 : Math.min(1, Math.max(0, (p - 0.3) / 0.55));
    plug.current?.setAttribute("transform", `translate(${IN + (OUT - IN) * (1 - t) ** 1.6} 0)`);
    setUp(t >= 1);
  }, { enter: true });

  return (
    <section ref={section} className="overflow-hidden bg-cable text-ink">
      <div className="mx-auto max-w-[1440px] px-5 pb-16 pt-20 sm:px-8 lg:pb-24 lg:pt-28">
        <h2 className="land-display text-[clamp(2.6rem,8.4vw,7.4rem)] leading-[0.9] text-ink">
          Your lab is <br className="hidden sm:block" />one cable away
        </h2>
        <svg viewBox="0 0 1200 260" className="my-8 block w-full overflow-visible" aria-hidden="true">
          <g ref={plug} transform={`translate(${OUT} 0)`}>
            <path d="M-1600 130 H560" stroke="var(--rack-ink)" strokeWidth="52" />
            <path d="M-1600 130 H560" stroke="var(--cable-console)" strokeWidth="38" />
            <path d="M520 82 H640 L668 92 V168 L640 178 H520 Z" fill="var(--cable-console)" stroke="var(--rack-ink)" strokeWidth="7" strokeLinejoin="round" />
            <path d="M548 84 V176 M574 84 V176 M600 84 V176" stroke="var(--rack-ink)" strokeWidth="5" />
            <rect x="664" y="78" width="176" height="104" rx="6" fill="var(--text-inverse)" stroke="var(--rack-ink)" strokeWidth="7" />
            <path d="M684 78 L790 52 H812" fill="none" stroke="var(--rack-ink)" strokeWidth="7" strokeLinecap="round" strokeLinejoin="round" />
            {["warning", "info", "success", "error"].map((c, i) => (
              <path key={c} d={`M668 ${100 + i * 20} H836`} stroke={`var(--status-${c})`} strokeWidth="8" />
            ))}
          </g>
          {/* The port: its front edge covers the plug once it is in. */}
          <path d="M760 8 H3000 V252 H760 V196 H800 V64 H760 Z" fill="var(--rack-steel)" stroke="var(--rack-ink)" strokeWidth="7" strokeLinejoin="round" />
          <text x="850" y="92" className="land-port-name">Gi0/0</text>
          <circle cx="870" cy="190" r="17" className={cn("land-link-led", up && "is-up")} />
          <circle cx="924" cy="190" r="17" className={cn("land-link-led is-activity", up && "is-up")} />
        </svg>
        <p className="min-h-12 font-mono text-sm leading-6 sm:text-base">
          {up ? "%LINEPROTO-5-UPDOWN: Line protocol on Interface GigabitEthernet0/0, changed state to up"
            : "GigabitEthernet0/0 is down, line protocol is down"}
        </p>
        <div className="mt-6"><AccountLinks /></div>
      </div>
    </section>
  );
}
