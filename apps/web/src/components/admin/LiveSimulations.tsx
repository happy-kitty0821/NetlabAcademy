"use client";

/**
 * Administrators: every lab running on the server right now.
 *
 * Who started it, which lab (and assignment) it is, how long it has run and
 * been idle, how big it is.  An administrator can end one: its owner's
 * workspace stops and says so.  The list refreshes every 10 seconds while
 * the page is in view.  Above it, how busy the server is now and over time
 * (ServerUsage).
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Activity, Clock, Cpu, Network, Power, RefreshCw, Search, ShieldAlert, Users,
} from "lucide-react";
import { Card, CardBody } from "@/components/ui/Card";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { useAuth } from "@/lib/auth-context";
import {
  endLiveSimulation, formatSpan, listLiveSimulations,
  type LiveSimulation, type LiveSimulationList,
} from "@/lib/live-simulations-api";
import { timeAgo } from "@/lib/notifications-api";
import { errorText } from "@/lib/users-api";
import { ServerUsage } from "./ServerUsage";

const REFRESH_MS = 10_000;
/** Idle longer than this shows as idle rather than in use. */
const ACTIVE_S = 60;
const IDLE_WARN_S = 5 * 60;

type Show = "all" | "assignments" | "idle";
type Notice = { kind: "ok" | "error"; text: string } | null;

const FIELD =
  "px-2 py-1.5 text-sm rounded-md bg-panel text-fg border border-line " +
  "focus:outline-none focus:border-accent";

function personName(s: LiveSimulation): string {
  return s.owner ? (s.owner.full_name || s.owner.email) : "Unknown";
}

function labName(s: LiveSimulation): string {
  return s.lab?.name ?? "Unsaved canvas";
}

export function LiveSimulations() {
  const { user: me, isLoading: authLoading } = useAuth();
  const confirm = useConfirm();
  const isAdmin = me?.role === "admin";

  const [data, setData] = useState<LiveSimulationList | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [endingId, setEndingId] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [show, setShow] = useState<Show>("all");
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(async () => {
    setRefreshing(true);
    try {
      setData(await listLiveSimulations());
      setLoadError(null);
      setNow(Date.now());
    } catch (err) {
      setLoadError(errorText(err));
    } finally {
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    if (!isAdmin) return;
    void load();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void load();
    }, REFRESH_MS);
    const onVisible = () => { if (document.visibilityState === "visible") void load(); };
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [isAdmin, load]);

  const labs = useMemo(() => data?.results ?? [], [data]);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    return labs.filter((s) => {
      if (show === "assignments" && !s.assignment) return false;
      if (show === "idle" && s.idle_seconds < IDLE_WARN_S) return false;
      if (!q) return true;
      return [personName(s), s.owner?.email, labName(s), s.assignment?.title, s.assignment?.course]
        .some((v) => v?.toLowerCase().includes(q));
    });
  }, [labs, query, show]);

  async function end(s: LiveSimulation) {
    const who = personName(s);
    const ok = await confirm({
      title: `End ${who}'s lab?`,
      message: `${labName(s)} stops at once and ${s.owner ? "their" : "the"} workspace says an administrator ended it. Device configuration they haven't saved is lost.`,
      confirmLabel: "End lab",
      tone: "danger",
      from: { label: labName(s), icon: Network },
      to: { label: "Ended", icon: Power },
      details: [
        { label: "Started by", value: s.owner ? `${who} (${s.owner.email})` : who },
        { label: "Running for", value: formatSpan((now - new Date(s.started_at).getTime()) / 1000) },
        { label: "Devices", value: s.device_count },
      ],
      log: `%SIM-4-ADMIN_STOP: ${labName(s)} (${s.owner?.email ?? "unknown"}) ended by administrator`,
    });
    if (!ok) return;
    setEndingId(s.id);
    setNotice(null);
    try {
      await endLiveSimulation(s.id);
      setNotice({ kind: "ok", text: `Ended ${who}'s lab ${labName(s)}.` });
    } catch (err) {
      setNotice({ kind: "error", text: `Could not end ${who}'s lab: ${errorText(err)}` });
    } finally {
      setEndingId(null);
      await load();
    }
  }

  if (authLoading) return null;

  if (!isAdmin) {
    return (
      <Card>
        <CardBody>
          <div className="flex flex-col items-center gap-2 py-10 text-center">
            <ShieldAlert size={20} className="text-warn" aria-hidden="true" />
            <p className="text-sm font-medium text-fg">Administrator access required</p>
            <p className="text-xs text-fg-muted">Only platform administrators can see everyone&apos;s running labs.</p>
          </div>
        </CardBody>
      </Card>
    );
  }

  const people = new Set(labs.map((s) => s.owner?.id ?? `lab:${s.id}`)).size;
  const devices = labs.reduce((n, s) => n + s.device_count, 0);
  const idle = labs.filter((s) => s.idle_seconds >= IDLE_WARN_S).length;

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold text-fg">Live labs</h1>
          <p className="mt-1 text-sm text-fg-muted">
            Labs running on the server right now. The list updates every 10 seconds.
          </p>
        </div>
        <button type="button" data-ripple onClick={() => void load()} disabled={refreshing}
          className="inline-flex items-center justify-center gap-1.5 self-start rounded-md border border-line bg-panel px-3 py-1.5 text-sm text-fg hover:bg-overlay disabled:opacity-60">
          <RefreshCw size={14} className={refreshing ? "animate-spin" : undefined} aria-hidden="true" />
          Refresh
        </button>
      </div>

      <dl className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Tile icon={Activity} label="Running labs" value={data ? labs.length : undefined} />
        <Tile icon={Users} label="People" value={data ? people : undefined} sub="With a lab running" />
        <Tile icon={Cpu} label="Devices" value={data ? devices : undefined} sub="Being simulated" />
        <Tile icon={Clock} label="Idle" value={data ? idle : undefined}
          sub={`Unused for ${IDLE_WARN_S / 60} min or more`} tone={idle ? "text-warn" : undefined} />
      </dl>

      <ServerUsage />

      {notice && (
        <div role={notice.kind === "error" ? "alert" : "status"}
          className={"rounded-md border px-3 py-2 text-sm " +
            (notice.kind === "error" ? "border-danger bg-danger/5 text-danger" : "border-ok bg-ok/5 text-ok")}>
          {notice.text}
        </div>
      )}

      <section className="rounded-xl border border-line bg-panel" aria-label="Running labs">
        <div className="flex flex-col gap-2 border-b border-line p-3 sm:flex-row sm:items-center">
          <label className="relative sm:w-72">
            <span className="sr-only">Search running labs</span>
            <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
            <input value={query} onChange={(e) => setQuery(e.target.value)}
              placeholder="Search person, lab or course" className={FIELD + " w-full pl-8"} />
          </label>
          <label>
            <span className="sr-only">Show</span>
            <select value={show} onChange={(e) => setShow(e.target.value as Show)} className={FIELD + " w-full sm:w-auto"}>
              <option value="all">All labs</option>
              <option value="assignments">Assignment work</option>
              <option value="idle">Idle</option>
            </select>
          </label>
        </div>

        {loadError && !data ? (
          <p role="alert" className="px-4 py-10 text-center text-sm text-danger">
            {loadError} <button className="underline" onClick={() => void load()}>Retry</button>
          </p>
        ) : !data ? (
          <div className="space-y-2 p-3" aria-busy="true">
            {[0, 1, 2].map((i) => <div key={i} className="h-12 animate-pulse rounded-lg bg-overlay" />)}
          </div>
        ) : shown.length === 0 ? (
          <div className="px-4 py-12 text-center">
            <p className="text-sm font-medium text-fg">
              {labs.length === 0 ? "No labs running" : "No running labs match"}
            </p>
            <p className="mt-1 text-xs text-fg-muted">
              {labs.length === 0
                ? "When someone presses Start in the workspace, their lab shows up here."
                : "Try another search or show all labs."}
            </p>
          </div>
        ) : (
          <>
            {/* Wide screens: a table. */}
            <div className="hidden overflow-x-auto md:block">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-line text-left text-xs uppercase tracking-wide text-fg-muted">
                    <th className="px-3 py-2 font-medium">Person</th>
                    <th className="px-3 py-2 font-medium">Lab</th>
                    <th className="px-3 py-2 font-medium">Started</th>
                    <th className="px-3 py-2 font-medium">Activity</th>
                    <th className="px-3 py-2 text-right font-medium">Size</th>
                    <th className="px-3 py-2 font-medium"><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((s) => (
                    <tr key={s.id} className={"border-b border-line last:border-0 " + (endingId === s.id ? "opacity-60" : "")}>
                      <td className="px-3 py-2.5"><Person s={s} /></td>
                      <td className="max-w-[18rem] px-3 py-2.5"><LabCell s={s} /></td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-fg-muted">
                        <time dateTime={s.started_at} title={new Date(s.started_at).toLocaleString()}>
                          {timeAgo(s.started_at, now)}
                        </time>
                      </td>
                      <td className="whitespace-nowrap px-3 py-2.5"><Idle seconds={s.idle_seconds} /></td>
                      <td className="whitespace-nowrap px-3 py-2.5 text-right tabular-nums text-fg-muted">
                        {s.device_count} dev · {s.link_count} cables
                      </td>
                      <td className="px-3 py-2.5 text-right">
                        <EndButton s={s} busy={endingId === s.id} onEnd={() => void end(s)} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Phones: one card per lab. */}
            <ul className="divide-y divide-line md:hidden">
              {shown.map((s) => (
                <li key={s.id} className={"space-y-2 p-3 " + (endingId === s.id ? "opacity-60" : "")}>
                  <div className="flex items-start justify-between gap-2">
                    <Person s={s} />
                    <EndButton s={s} busy={endingId === s.id} onEnd={() => void end(s)} />
                  </div>
                  <LabCell s={s} />
                  <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-fg-muted">
                    <Idle seconds={s.idle_seconds} />
                    <span>Started {timeAgo(s.started_at, now)}</span>
                    <span className="tabular-nums">{s.device_count} devices · {s.link_count} cables</span>
                  </div>
                </li>
              ))}
            </ul>
          </>
        )}
      </section>

      {data && (
        <p className="text-xs text-fg-muted">
          Labs left unused for {data.idle_limit_minutes} minutes end on their own (the tab was closed).
          Each person can run {data.per_user_limit} labs at once; starting another ends the one they used least recently.
          {loadError && <span className="text-danger"> Last refresh failed: {loadError}</span>}
        </p>
      )}
    </div>
  );
}

function Tile({ icon: Icon, label, value, sub, tone }: {
  icon: React.ElementType; label: string; value: number | undefined; sub?: string; tone?: string;
}) {
  return (
    <div className="rounded-xl border border-line bg-panel p-3.5">
      <dt className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
        <Icon size={12} aria-hidden="true" /> {label}
      </dt>
      <dd className={"mt-1.5 text-2xl font-semibold tabular-nums " + (tone ?? "text-fg")}>
        {value ?? <span className="inline-block h-7 w-10 animate-pulse rounded bg-overlay align-middle" />}
      </dd>
      {sub && <dd className="mt-0.5 truncate text-[11px] text-fg-muted">{sub}</dd>}
    </div>
  );
}

function Person({ s }: { s: LiveSimulation }) {
  return (
    <div className="min-w-0">
      <p className="truncate font-medium text-fg">
        {personName(s)}
        {s.owner && s.owner.role !== "student" && (
          <span className="ml-1.5 rounded border border-line px-1 py-px text-[10px] font-medium uppercase tracking-wide text-fg-muted">
            {s.owner.role}
          </span>
        )}
      </p>
      {s.owner?.full_name && <p className="truncate text-[11px] text-fg-muted">{s.owner.email}</p>}
    </div>
  );
}

function LabCell({ s }: { s: LiveSimulation }) {
  return (
    <div className="min-w-0">
      <p className={"truncate " + (s.lab ? "text-fg" : "italic text-fg-muted")} title={labName(s)}>{labName(s)}</p>
      {s.assignment && (
        <Link href={`/courses/${s.assignment.course_id}/assignments/${s.assignment.id}`}
          className="block truncate text-[11px] text-accent hover:underline">
          {s.assignment.course} · {s.assignment.title}
        </Link>
      )}
    </div>
  );
}

function Idle({ seconds }: { seconds: number }) {
  const active = seconds < ACTIVE_S;
  const warn = seconds >= IDLE_WARN_S;
  return (
    <span className={"inline-flex items-center gap-1.5 " + (active ? "text-ok" : warn ? "text-warn" : "text-fg-muted")}>
      <span aria-hidden="true" className={"h-1.5 w-1.5 rounded-full " + (active ? "bg-ok" : warn ? "bg-warn" : "bg-fg-subtle")} />
      {active ? "In use" : `Idle ${formatSpan(seconds)}`}
    </span>
  );
}

function EndButton({ s, busy, onEnd }: { s: LiveSimulation; busy: boolean; onEnd: () => void }) {
  return (
    <button type="button" data-ripple onClick={onEnd} disabled={busy}
      aria-label={`End ${personName(s)}'s lab ${labName(s)}`}
      className="inline-flex shrink-0 items-center gap-1.5 rounded-md border border-line px-2.5 py-1 text-xs font-medium text-danger hover:border-danger hover:bg-danger/5 disabled:opacity-60">
      <Power size={12} aria-hidden="true" /> {busy ? "Ending…" : "End"}
    </button>
  );
}
