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
