"use client";

/**
 * A small time-series line chart in plain SVG, for the Live labs usage
 * history: one y-axis, recessive grid, 2px lines that break where there is
 * no data, an optional shaded band (e.g. average up to peak), direct labels
 * at the last point when there is more than one line, and a crosshair with
 * a tooltip that lists every series at the hovered time (pointer, or the
 * arrow keys once the chart has focus).
 */

import { useEffect, useMemo, useRef, useState } from "react";

export interface ChartSeries {
  key: string;
  label: string;
  /** CSS color. */
  color: string;
  values: (number | null)[];
}

export interface ChartBand {
  label: string;
  color: string;
  low: (number | null)[];
  high: (number | null)[];
}

interface Props {
  title: string;
  /** Bucket start times (ms). */
  times: number[];
  series: ChartSeries[];
  band?: ChartBand;
  /** Fixed top of the y-axis (100 for percentages); otherwise from the data. */
  yMax?: number;
  format: (v: number) => string;
  formatTime: (t: number) => string;
  /** Tooltip time: a bucket's span. */
  formatSpan: (t: number) => string;
  height?: number;
}

const PAD = { top: 10, right: 44, bottom: 22, left: 36 };

/** An axis top at or above `max` whose four gridline steps are round
 * (1, 2 or 5 x 10^n each): 27 -> 40, 99 -> 100, at least 4. */
function niceMax(max: number): number {
  const want = Math.max(1, max / 4);
  const p = 10 ** Math.floor(Math.log10(want));
  for (const m of [1, 2, 5, 10]) if (m * p >= want) return 4 * m * p;
  return 40 * p;
}

/** SVG path for values, a new segment after every gap. */
function linePath(values: (number | null)[], x: (i: number) => number, y: (v: number) => number): string {
  let d = "";
  let pen = false;
  values.forEach((v, i) => {
    if (v == null) { pen = false; return; }
    d += `${pen ? "L" : "M"}${x(i).toFixed(1)},${y(v).toFixed(1)}`;
    pen = true;
  });
  return d;
}

/** Closed areas between low and high, one per unbroken run. */
function bandPath(low: (number | null)[], high: (number | null)[], x: (i: number) => number, y: (v: number) => number): string {
  let d = "";
  let run: number[] = [];
  const flush = () => {
    if (run.length) {
      d += "M" + run.map((i) => `${x(i).toFixed(1)},${y(high[i]!).toFixed(1)}`).join("L");
      d += "L" + [...run].reverse().map((i) => `${x(i).toFixed(1)},${y(low[i]!).toFixed(1)}`).join("L") + "Z";
    }
    run = [];
  };
  low.forEach((l, i) => (l == null || high[i] == null ? flush() : run.push(i)));
  flush();
  return d;
}

export function UsageChart({ title, times, series, band, yMax, format, formatTime, formatSpan, height = 160 }: Props) {
  const wrap = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [hover, setHover] = useState<number | null>(null);

  useEffect(() => {
    const el = wrap.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const n = times.length;
  const top = useMemo(() => {
    if (yMax != null) return yMax;
    let m = 0;
    for (const s of series) for (const v of s.values) if (v != null && v > m) m = v;
    if (band) for (const v of band.high) if (v != null && v > m) m = v;
    return niceMax(m);
  }, [series, band, yMax]);

  const plotW = Math.max(0, width - PAD.left - PAD.right);
  const plotH = height - PAD.top - PAD.bottom;
  const x = (i: number) => PAD.left + (n <= 1 ? plotW / 2 : (i / (n - 1)) * plotW);
  const y = (v: number) => PAD.top + plotH - (Math.min(v, top) / top) * plotH;
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => f * top);
  // A time label per ~110px, 2 to 5 of them, so they never run into each other.
  const xCount = Math.max(2, Math.min(5, Math.floor(plotW / 110) + 1));
  const xTicks = n ? Array.from({ length: xCount }, (_, k) => Math.round((k / (xCount - 1)) * (n - 1))) : [];
  const hasData = series.some((s) => s.values.some((v) => v != null));

  function pick(clientX: number) {
    const el = wrap.current;
    if (!el || n === 0) return;
    const px = clientX - el.getBoundingClientRect().left;
    const i = Math.round(((px - PAD.left) / Math.max(1, plotW)) * (n - 1));
    setHover(Math.max(0, Math.min(n - 1, i)));
  }

  function onKey(e: React.KeyboardEvent) {
    if (!n) return;
    const step = e.shiftKey ? 10 : 1;
    if (e.key === "ArrowLeft") { setHover((h) => Math.max(0, (h ?? n - 1) - step)); e.preventDefault(); }
    else if (e.key === "ArrowRight") { setHover((h) => Math.min(n - 1, (h ?? 0) + step)); e.preventDefault(); }
    else if (e.key === "Home") { setHover(0); e.preventDefault(); }
    else if (e.key === "End") { setHover(n - 1); e.preventDefault(); }
    else if (e.key === "Escape") setHover(null);
  }

  // Direct labels at each line's last value (more than one line), nudged apart.
  const endLabels = useMemo(() => {
    if (series.length < 2) return [];
    const out = series.flatMap((s) => {
      for (let i = s.values.length - 1; i >= 0; i--) {
        const v = s.values[i];
        if (v != null) return [{ key: s.key, label: s.label, i, y: y(v) }];
      }
      return [];
    }).sort((a, b) => a.y - b.y);
    for (let k = 1; k < out.length; k++) if (out[k].y - out[k - 1].y < 12) out[k].y = out[k - 1].y + 12;
    return out;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [series, width, top]);

  const h = hover;
  const tipLeft = h != null ? x(h) : 0;
  const tipOnLeft = h != null && tipLeft > width * 0.6;

  return (
    <figure className="min-w-0">
      <figcaption className="mb-1.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
        <span className="font-medium text-fg">{title}</span>
        {(series.length > 1 || band) && (
          <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-fg-muted">
            {series.map((s) => (
              <span key={s.key} className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className="h-0.5 w-3 rounded-full" style={{ background: s.color }} />
                {s.label}
              </span>
            ))}
            {band && (
              <span className="inline-flex items-center gap-1.5">
                <span aria-hidden="true" className="h-2 w-3 rounded-sm" style={{ background: band.color, opacity: 0.22 }} />
                {band.label}
              </span>
            )}
          </span>
        )}
      </figcaption>
      <div ref={wrap} className="relative rounded-md outline-none focus-visible:ring-2 focus-visible:ring-accent"
        style={{ height }}
        tabIndex={0}
        role="img"
        aria-label={`${title}. Use the left and right arrow keys to read values.`}
        onPointerMove={(e) => pick(e.clientX)}
        onPointerDown={(e) => pick(e.clientX)}
        onPointerLeave={() => setHover(null)}
        onKeyDown={onKey}
        onBlur={() => setHover(null)}>
        {width > 0 && (
          <svg width={width} height={height} className="block select-none" aria-hidden="true">
            {ticks.map((t) => (
              <g key={t}>
                <line x1={PAD.left} x2={PAD.left + plotW} y1={y(t)} y2={y(t)}
                  stroke="var(--canvas-grid)" strokeWidth={1} />
                <text x={PAD.left - 6} y={y(t)} dy="0.32em" textAnchor="end"
                  className="fill-fg-subtle text-[10px] tabular-nums">{format(t)}</text>
              </g>
            ))}
            {xTicks.map((i, k) => (
              <text key={k} x={x(i)} y={height - 6}
                textAnchor={k === 0 ? "start" : k === xTicks.length - 1 ? "end" : "middle"}
                className="fill-fg-subtle text-[10px]">{formatTime(times[i])}</text>
            ))}
            {band && (
              <path d={bandPath(band.low, band.high, x, y)} fill={band.color} opacity={0.18} />
            )}
            {series.map((s) => (
              <path key={s.key} d={linePath(s.values, x, y)} fill="none" stroke={s.color}
                strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            ))}
            {/* A lone point between gaps has no line: draw it as a dot. */}
            {series.map((s) => s.values.map((v, i) => (
              v != null && s.values[i - 1] == null && s.values[i + 1] == null
                ? <circle key={`${s.key}-${i}`} cx={x(i)} cy={y(v)} r={2.5} fill={s.color} />
                : null
            )))}
            {endLabels.map((l) => (
              <text key={l.key} x={x(l.i) + 6} y={l.y} dy="0.32em" className="fill-fg-muted text-[10px]">{l.label}</text>
            ))}
            {h != null && (
              <g>
                <line x1={x(h)} x2={x(h)} y1={PAD.top} y2={PAD.top + plotH} stroke="var(--text-muted)" strokeWidth={1} />
                {series.map((s) => s.values[h] != null && (
                  <circle key={s.key} cx={x(h)} cy={y(s.values[h]!)} r={4} fill={s.color}
                    stroke="var(--surface-raised)" strokeWidth={2} />
                ))}
              </g>
            )}
          </svg>
        )}
        {width > 0 && !hasData && (
          <p className="absolute inset-0 flex items-center justify-center text-xs text-fg-muted">
            No samples saved in this range yet
          </p>
        )}
        {h != null && hasData && (
          <div className="pointer-events-none absolute z-10 min-w-[9rem] rounded-md border border-line bg-panel px-2.5 py-2 text-xs shadow-sm"
            style={{ top: PAD.top, ...(tipOnLeft ? { right: width - tipLeft + 10 } : { left: tipLeft + 10 }) }}>
            <p className="mb-1 text-[11px] text-fg-muted">{formatSpan(times[h])}</p>
            {series.map((s) => (
              <p key={s.key} className="flex items-center gap-2">
                <span aria-hidden="true" className="h-0.5 w-3 shrink-0 rounded-full" style={{ background: s.color }} />
                <span className="font-semibold tabular-nums text-fg">{s.values[h] == null ? "—" : format(s.values[h]!)}</span>
                <span className="text-fg-muted">{s.label}</span>
              </p>
            ))}
            {band && (
              <p className="flex items-center gap-2">
                <span aria-hidden="true" className="h-2 w-3 shrink-0 rounded-sm" style={{ background: band.color, opacity: 0.22 }} />
                <span className="font-semibold tabular-nums text-fg">{band.high[h] == null ? "—" : format(band.high[h]!)}</span>
                <span className="text-fg-muted">{band.label}</span>
              </p>
            )}
            {series.every((s) => s.values[h] == null) && (
              <p className="text-fg-muted">No samples (server off)</p>
            )}
          </div>
        )}
      </div>
    </figure>
  );
}
