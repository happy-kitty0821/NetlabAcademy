"use client";

/**
 * Administrators' Live labs page: how busy the server is.
 *
 * Now: the machine's CPU and memory, and each API process (the main API
 * and every lab worker) with its labs, CPU (of one core) and memory,
 * refreshed every 5 seconds while the page is in view.
 *
 * History: what the server saved every minute (labs and people at once,
 * CPU, memory), over the last hour up to the last 90 days, as charts or a
 * table.  Refreshed every minute.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import { AlertTriangle, Cpu, MemoryStick, Server, Table2, LineChart } from "lucide-react";
import {
  formatBytes, getLabUsage, getUsageHistory,
  type LabUsage, type UsageHistory, type UsageProcess, type UsageRange,
} from "@/lib/live-simulations-api";
import { errorText } from "@/lib/users-api";
import { UsageChart } from "./UsageChart";

const NOW_MS = 5_000;
const HISTORY_MS = 60_000;
// Categorical slots 1 and 2 of the charts' validated palette.
const SERIES_1 = "#257de0";
const SERIES_2 = "#f47230";
// Busy enough to point out.
const WARN_PERCENT = 85;

const RANGES: { key: UsageRange; label: string; long: string }[] = [
  { key: "1h", label: "1 h", long: "last hour" },
  { key: "24h", label: "24 h", long: "last 24 hours" },
  { key: "7d", label: "7 d", long: "last 7 days" },
  { key: "30d", label: "30 d", long: "last 30 days" },
  { key: "90d", label: "90 d", long: "last 90 days" },
];

const pct = (v: number) => `${Math.round(v)}%`;
const count = (v: number) => `${Math.round(v)}`;

function useVisibleInterval(fn: () => void, ms: number, enabled: boolean) {
  useEffect(() => {
    if (!enabled) return;
    fn();
    const timer = window.setInterval(() => { if (document.visibilityState === "visible") fn(); }, ms);
    const onVisible = () => { if (document.visibilityState === "visible") fn(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => { window.clearInterval(timer); document.removeEventListener("visibilitychange", onVisible); };
  }, [fn, ms, enabled]);
}

export function ServerUsage() {
  const [now, setNow] = useState<LabUsage | null>(null);
  const [nowError, setNowError] = useState<string | null>(null);
  const [range, setRange] = useState<UsageRange>("24h");
  const [history, setHistory] = useState<UsageHistory | null>(null);
  const [historyError, setHistoryError] = useState<string | null>(null);
  const [asTable, setAsTable] = useState(false);

  const loadNow = useCallback(async () => {
    try { setNow(await getLabUsage()); setNowError(null); }
    catch (err) { setNowError(errorText(err)); }
  }, []);
  const loadHistory = useCallback(async () => {
    try { setHistory(await getUsageHistory(range)); setHistoryError(null); }
    catch (err) { setHistoryError(errorText(err)); }
  }, [range]);

  useVisibleInterval(loadNow, NOW_MS, true);
  useVisibleInterval(loadHistory, HISTORY_MS, true);

  return (
    <section className="space-y-3 rounded-xl border border-line bg-panel p-4" aria-labelledby="server-usage">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <h2 id="server-usage" className="text-sm font-semibold text-fg">Server</h2>
        {now && (
          <p className="text-[11px] text-fg-muted">
            {now.server.platform} · {now.server.cpu_count} CPU cores · {formatBytes(now.server.memory_total)} memory
          </p>
        )}
      </div>

      {nowError && !now ? (
        <p role="alert" className="text-sm text-danger">
          {nowError} <button className="underline" onClick={() => void loadNow()}>Retry</button>
        </p>
      ) : (
        <div className="grid gap-3 lg:grid-cols-[minmax(0,2fr)_minmax(0,3fr)]">
          <div className="grid grid-cols-2 gap-3">
            <Gauge icon={Cpu} label="CPU" value={now?.server.cpu_percent}
              sub={now ? `All ${now.server.cpu_count} cores` : undefined} />
            <Gauge icon={MemoryStick} label="Memory" value={now?.server.memory_percent}
              sub={now ? `${formatBytes(now.server.memory_used)} of ${formatBytes(now.server.memory_total)}` : undefined} />
          </div>
          <Processes usage={now} />
        </div>
      )}

      <div className="border-t border-line pt-3">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div>
            <h3 className="text-sm font-medium text-fg">History</h3>
            <p className="text-[11px] text-fg-muted">
              {history?.peak
                ? <>Most labs at once in the {RANGES.find((r) => r.key === range)!.long}: <span className="font-medium text-fg">{history.peak.labs}</span> ({history.peak.people} {history.peak.people === 1 ? "person" : "people"}), {new Date(history.peak.at).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}</>
                : "Saved every minute while the server runs."}
            </p>
          </div>
          <div className="flex items-center gap-2">
            <div role="radiogroup" aria-label="Time range" className="inline-flex rounded-md border border-line p-0.5">
              {RANGES.map((r) => (
                <button key={r.key} type="button" role="radio" aria-checked={range === r.key}
                  onClick={() => setRange(r.key)}
                  className={"whitespace-nowrap rounded px-2 py-1 text-xs tabular-nums " +
                    (range === r.key ? "bg-accent-subtle font-medium text-accent-strong" : "text-fg-muted hover:bg-overlay")}>
                  {r.label}
                </button>
              ))}
            </div>
            <button type="button" data-ripple onClick={() => setAsTable((t) => !t)} aria-pressed={asTable}
              className="inline-flex items-center gap-1.5 rounded-md border border-line px-2 py-1 text-xs text-fg-muted hover:bg-overlay">
              {asTable ? <LineChart size={12} aria-hidden="true" /> : <Table2 size={12} aria-hidden="true" />}
              {asTable ? "Charts" : "Table"}
            </button>
          </div>
        </div>

        {historyError && !history ? (
          <p role="alert" className="text-sm text-danger">
            {historyError} <button className="underline" onClick={() => void loadHistory()}>Retry</button>
          </p>
        ) : !history || history.range !== range ? (
          <div className="grid gap-4 lg:grid-cols-3" aria-busy="true">
            {[0, 1, 2].map((i) => <div key={i} className="h-44 animate-pulse rounded-lg bg-overlay" />)}
          </div>
        ) : asTable ? (
          <HistoryTable history={history} />
        ) : (
          <HistoryCharts history={history} />
        )}
        {history && (
          <p className="mt-2 text-[11px] text-fg-muted">
            Kept for {history.keep_days} days. Labs and people are the most at once in each
            {" "}{spanWords(history.bucket_seconds)}; CPU and memory are averages.
          </p>
        )}
      </div>
    </section>
  );
}

function spanWords(seconds: number): string {
  if (seconds < 3600) return `${seconds / 60 === 1 ? "minute" : `${seconds / 60} minutes`}`;
  return seconds === 3600 ? "hour" : `${seconds / 3600} hours`;
}

function Gauge({ icon: Icon, label, value, sub }: {
  icon: React.ElementType; label: string; value: number | undefined; sub?: string;
}) {
  const warn = value != null && value >= WARN_PERCENT;
  return (
    <div className="rounded-lg border border-line p-3">
      <p className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
        <Icon size={12} aria-hidden="true" /> {label}
      </p>
      <p className="mt-1.5 flex items-baseline gap-1.5 text-2xl font-semibold tabular-nums text-fg">
        {value == null ? <span className="inline-block h-7 w-12 animate-pulse rounded bg-overlay" /> : pct(value)}
        {warn && (
          <span className="inline-flex items-center gap-1 text-xs font-medium text-warn">
            <AlertTriangle size={12} aria-hidden="true" /> High
          </span>
        )}
      </p>
      <Bar value={value} warn={warn} label={`${label} in use`} />
      {sub && <p className="mt-1 truncate text-[11px] text-fg-muted">{sub}</p>}
    </div>
  );
}

function Bar({ value, warn, label }: { value: number | null | undefined; warn: boolean; label: string }) {
  return (
    <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-overlay" role="meter"
      aria-label={label} aria-valuemin={0} aria-valuemax={100} aria-valuenow={value ?? undefined}>
      <div className={"h-full rounded-full transition-[width] duration-500 " + (warn ? "bg-warn" : "bg-accent")}
        style={{ width: `${Math.min(100, Math.max(0, value ?? 0))}%` }} />
    </div>
  );
}

function processName(p: UsageProcess): string {
  return p.role === "api" ? "Main API" : `Lab worker ${p.index! + 1}`;
}

function Processes({ usage }: { usage: LabUsage | null }) {
  if (!usage) {
    return <div className="h-32 animate-pulse rounded-lg bg-overlay" aria-busy="true" />;
  }
  const workers = usage.processes.some((p) => p.role === "worker");
  return (
    <div className="min-w-0 overflow-x-auto rounded-lg border border-line">
      <table className="w-full text-sm">
        <caption className="sr-only">API processes</caption>
        <thead>
          <tr className="border-b border-line text-left text-[11px] uppercase tracking-wide text-fg-muted">
            <th className="px-3 py-1.5 font-medium">Process</th>
            <th className="px-3 py-1.5 text-right font-medium">Labs</th>
            <th className="w-[38%] px-3 py-1.5 font-medium">CPU <span className="normal-case tracking-normal">(of one core)</span></th>
            <th className="px-3 py-1.5 text-right font-medium">Memory</th>
          </tr>
        </thead>
        <tbody>
          {usage.processes.map((p) => {
            const cpu = p.cpu_percent;
            const warn = cpu != null && cpu >= WARN_PERCENT;
            return (
              <tr key={`${p.role}-${p.index}`} className="border-b border-line last:border-0">
                <td className="whitespace-nowrap px-3 py-2">
                  <span className="inline-flex items-center gap-1.5 text-fg">
                    <Server size={12} className="text-fg-subtle" aria-hidden="true" />
                    {processName(p)}
                  </span>
                  {!p.up && (
                    <span className="ml-2 inline-flex items-center gap-1 text-xs text-danger">
                      <AlertTriangle size={11} aria-hidden="true" /> Not responding
                    </span>
                  )}
                </td>
                <td className="px-3 py-2 text-right tabular-nums text-fg-muted">{p.labs ?? "—"}</td>
                <td className="px-3 py-2">
                  {cpu == null ? <span className="text-fg-muted">—</span> : (
                    <div className="flex items-center gap-2">
                      <span className={"w-10 shrink-0 text-right tabular-nums " + (warn ? "font-medium text-warn" : "text-fg")}>{pct(cpu)}</span>
                      <div className="min-w-0 flex-1"><Bar value={cpu} warn={warn} label={`${processName(p)} CPU`} /></div>
                    </div>
                  )}
                </td>
                <td className="whitespace-nowrap px-3 py-2 text-right tabular-nums text-fg-muted">
                  {p.memory == null ? "—" : formatBytes(p.memory)}
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
      {!workers && (
        <p className="border-t border-line px-3 py-1.5 text-[11px] text-fg-muted">
          Labs run in the main API process. Start the server with lab workers to use more CPU cores.
        </p>
      )}
    </div>
  );
}

function timeFormats(range: UsageRange, bucketSeconds: number) {
  const short: Intl.DateTimeFormatOptions =
    range === "1h" ? { hour: "2-digit", minute: "2-digit" }
      // A day apart at both ends: the weekday tells them apart.
      : range === "24h" || range === "7d" ? { weekday: "short", hour: "2-digit" }
        : { day: "numeric", month: "short" };
  const tick = (t: number) => new Date(t).toLocaleString([], short);
  const span = (t: number) => {
    const a = new Date(t);
    const b = new Date(t + bucketSeconds * 1000);
    const day: Intl.DateTimeFormatOptions = { weekday: "short", day: "numeric", month: "short" };
    const hm: Intl.DateTimeFormatOptions = { hour: "2-digit", minute: "2-digit" };
    if (bucketSeconds <= 60) return `${a.toLocaleDateString([], day)}, ${a.toLocaleTimeString([], hm)}`;
    return `${a.toLocaleDateString([], day)}, ${a.toLocaleTimeString([], hm)}–${b.toLocaleTimeString([], hm)}`;
  };
  return { tick, span };
}

function HistoryCharts({ history }: { history: UsageHistory }) {
  const { points } = history;
  const times = useMemo(() => points.map((p) => new Date(p.at).getTime()), [points]);
  const { tick, span } = timeFormats(history.range, history.bucket_seconds);
  return (
    <div className="grid gap-5 lg:grid-cols-3">
      <UsageChart title="Labs and people" times={times} format={count} formatTime={tick} formatSpan={span}
        series={[
          { key: "labs", label: "Labs", color: SERIES_1, values: points.map((p) => p.labs) },
          { key: "people", label: "People", color: SERIES_2, values: points.map((p) => p.people) },
        ]} />
      <UsageChart title="CPU, all cores" times={times} yMax={100} format={pct} formatTime={tick} formatSpan={span}
        series={[{ key: "cpu", label: "Average", color: SERIES_1, values: points.map((p) => p.cpu_percent) }]}
        band={{ label: "Peak", color: SERIES_1, low: points.map((p) => p.cpu_percent), high: points.map((p) => p.cpu_max) }} />
      <UsageChart title="Memory in use" times={times} yMax={100} format={pct} formatTime={tick} formatSpan={span}
        series={[{ key: "mem", label: "Memory", color: SERIES_1, values: points.map((p) => p.memory_percent) }]} />
    </div>
  );
}

function HistoryTable({ history }: { history: UsageHistory }) {
  const { span } = timeFormats(history.range, history.bucket_seconds);
  const rows = history.points.filter((p) => p.labs != null).reverse();
  if (rows.length === 0) {
    return <p className="py-6 text-center text-xs text-fg-muted">No samples saved in this range yet</p>;
  }
  return (
    <div className="max-h-80 overflow-auto rounded-lg border border-line">
      <table className="w-full text-sm">
        <caption className="sr-only">Server usage history, newest first</caption>
        <thead className="sticky top-0 bg-panel">
          <tr className="border-b border-line text-left text-[11px] uppercase tracking-wide text-fg-muted">
            <th className="px-3 py-1.5 font-medium">Time</th>
            <th className="px-3 py-1.5 text-right font-medium">Labs</th>
            <th className="px-3 py-1.5 text-right font-medium">People</th>
            <th className="px-3 py-1.5 text-right font-medium">CPU avg</th>
            <th className="px-3 py-1.5 text-right font-medium">CPU peak</th>
            <th className="px-3 py-1.5 text-right font-medium">Memory</th>
          </tr>
        </thead>
        <tbody className="tabular-nums">
          {rows.map((p) => (
            <tr key={p.at} className="border-b border-line last:border-0">
              <td className="whitespace-nowrap px-3 py-1.5 text-fg-muted">{span(new Date(p.at).getTime())}</td>
              <td className="px-3 py-1.5 text-right text-fg">{p.labs}</td>
              <td className="px-3 py-1.5 text-right text-fg">{p.people}</td>
              <td className="px-3 py-1.5 text-right text-fg">{pct(p.cpu_percent!)}</td>
              <td className="px-3 py-1.5 text-right text-fg-muted">{pct(p.cpu_max!)}</td>
              <td className="px-3 py-1.5 text-right text-fg">{pct(p.memory_percent!)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
