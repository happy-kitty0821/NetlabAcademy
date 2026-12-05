/**
 * Administrators: the labs running on the server right now,
 * /api/v1/labs/live-simulations/.
 */

import { apiFetch } from "./api";
import type { CoursePerson } from "./courses-api";

export interface LiveSimulation {
  id: string;
  /** Who started it; null for a lab started outside a request. */
  owner: CoursePerson | null;
  /** The saved lab it runs, if it was started from one. */
  lab: { id: string; name: string } | null;
  /** The assignment that lab is a student's work for. */
  assignment: { id: string; title: string; course_id: string; course: string } | null;
  started_at: string;
  /** Seconds since the owner's workspace last asked for anything. */
  idle_seconds: number;
  device_count: number;
  link_count: number;
  consoles_open: number;
}

export interface LiveSimulationList {
  results: LiveSimulation[];
  /** Labs idle this long are ended. */
  idle_limit_minutes: number;
  /** Labs one person can run at once. */
  per_user_limit: number;
}

export function listLiveSimulations(): Promise<LiveSimulationList> {
  return apiFetch<LiveSimulationList>("/labs/live-simulations/");
}

export function endLiveSimulation(id: string): Promise<void> {
  return apiFetch<void>(`/labs/live-simulations/${id}/`, { method: "DELETE" });
}

/** "45 s", "12 min", "2 h 5 min". */
export function formatSpan(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 60) return `${s} s`;
  const m = Math.floor(s / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  return m % 60 ? `${h} h ${m % 60} min` : `${h} h`;
}

// ── Server usage ─────────────────────────────────────────────────────────────

export interface UsageProcess {
  /** "api": the main API process; "worker": a lab worker. */
  role: "api" | "worker";
  index: number | null;
  /** False when a lab worker didn't answer. */
  up: boolean;
  /** Labs it runs (null for the main API when labs run in workers). */
  labs: number | null;
  pid: number | null;
  /** Percent of one CPU core. */
  cpu_percent: number | null;
  /** Bytes in use. */
  memory: number | null;
}

export interface LabUsage {
  at: string;
  labs: number;
  people: number;
  idle_labs: number;
  devices: number;
  server: {
    /** Percent of all cores. */
    cpu_percent: number;
    cpu_count: number;
    memory_used: number;
    memory_total: number;
    memory_percent: number;
    platform: string;
  };
  processes: UsageProcess[];
  workers_down: number[];
}

export type UsageRange = "1h" | "24h" | "7d" | "30d" | "90d";

export interface UsagePoint {
  /** Start of the bucket. */
  at: string;
  /** null: no sample in this bucket (the server was off). */
  labs: number | null;
  people: number | null;
  cpu_percent: number | null;
  cpu_max: number | null;
  memory_percent: number | null;
  api_cpu_percent: number | null;
}

export interface UsageHistory {
  range: UsageRange;
  bucket_seconds: number;
  points: UsagePoint[];
  /** The most labs at once in the range, and when. */
  peak: { labs: number; people: number; at: string } | null;
  sample_every_seconds: number;
  keep_days: number;
}

export function getLabUsage(): Promise<LabUsage> {
  return apiFetch<LabUsage>("/labs/live-simulations/usage/");
}

export function getUsageHistory(range: UsageRange): Promise<UsageHistory> {
  return apiFetch<UsageHistory>(`/labs/live-simulations/usage/history/?range=${range}`);
}

/** "512 MB", "3.4 GB". */
export function formatBytes(bytes: number): string {
  if (bytes < 1024 ** 3) return `${Math.round(bytes / 1024 ** 2)} MB`;
  return `${(bytes / 1024 ** 3).toFixed(1)} GB`;
}
