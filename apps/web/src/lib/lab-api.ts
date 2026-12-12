/**
 * Saved-lab client for /api/v1/labs/labs/.
 *
 * A saved lab stores the workspace canvas exactly as drawn (React Flow
 * nodes with positions, and edges), so reopening it restores the layout.
 *
 * A lab is private to its owner until they share it; then every signed-in
 * user can open it and make their own copy (another user's private lab
 * returns 404).  Only the owner can save changes to a lab: a copy is a new
 * lab of the copier's, with ``parent`` naming the lab it came from.
 */

import type { Edge } from "@xyflow/react";
import { apiFetch } from "./api";
import type { DeviceNode } from "./deviceTypes";
import type { PaginatedResponse, Role } from "@/types/api";

/** "public" is shown as "Shared": every signed-in user can open and copy it. */
export type LabVisibility = "private" | "public";

/** The lab a copy was made from. */
export interface LabParent {
  id: string;
  name: string;
  owner_name: string;
  /** The caller can still open it (theirs, or still shared). */
  available: boolean;
}

interface LabMeta {
  visibility: LabVisibility;
  owner_name: string;
  owner_role: Role;
  is_owner: boolean;
  parent: LabParent | null;
  copy_count: number;
  /** The owner's folder for it (null at the top, and for anyone else's lab). */
  folder: string | null;
  /** Set when the lab is a student's work for an assignment (seen by them and the course's managers). */
  assignment: LabAssignment | null;
}

/** The assignment a lab is a student's work for. */
export interface LabAssignment {
  id: string;
  title: string;
  course_id: string;
  course_name: string;
  status: "in_progress" | "submitted" | "returned";
  /** Turned in: it can't be saved over until it's unsubmitted or returned. */
  locked: boolean;
  /** One lab only (not lists): why it can't be turned in, and turn-ins left (null: no limit). */
  turn_in_block?: "closed" | "limit" | null;
  turn_ins_left?: number | null;
  /** The starting lab's devices, when the assignment has automatic checks (they find devices by id). */
  starter_devices?: { id: string; hostname: string }[];
}

export interface LabSummary extends LabMeta {
  id: string;
  name: string;
  description: string;
  created_at: string;
  updated_at: string;
  device_count: number;
  link_count: number;
}

export interface LabTopology {
  nodes: DeviceNode[];
  edges: Edge[];
}

export interface Lab extends LabMeta {
  id: string;
  name: string;
  description: string;
  topology: LabTopology;
  created_at: string;
  updated_at: string;
}

/** The caller's own labs (copies they made included). */
export async function listLabs(): Promise<LabSummary[]> {
  return apiFetch<LabSummary[]>("/labs/labs/");
}

export interface SharedLabFilters {
  q?: string;
  role?: Role | "";
  /** Leave out the caller's own shared labs. */
  excludeMine?: boolean;
  page?: number;
}

/** Every shared lab, newest change first, 20 to a page. */
export async function listSharedLabs(filters: SharedLabFilters = {}): Promise<PaginatedResponse<LabSummary>> {
  const params = new URLSearchParams();
  if (filters.q?.trim()) params.set("q", filters.q.trim());
  if (filters.role) params.set("role", filters.role);
  if (filters.excludeMine) params.set("mine", "0");
  if (filters.page && filters.page > 1) params.set("page", String(filters.page));
  const query = params.toString();
  return apiFetch<PaginatedResponse<LabSummary>>(`/labs/labs/shared/${query ? `?${query}` : ""}`);
}

/** Copy a lab (your own, or a shared one) into your labs.  Returns the copy. */
export async function copyLab(id: string, name?: string): Promise<Lab> {
  return apiFetch<Lab>(`/labs/labs/${id}/copy/`, {
    method: "POST", body: JSON.stringify(name ? { name } : {}),
  });
}

export async function setLabVisibility(id: string, visibility: LabVisibility): Promise<Lab> {
  return apiFetch<Lab>(`/labs/labs/${id}/`, { method: "PATCH", body: JSON.stringify({ visibility }) });
}

export async function getLab(id: string): Promise<Lab> {
  return apiFetch<Lab>(`/labs/labs/${id}/`);
}

export async function createLab(data: {
  name: string;
  description?: string;
  topology: LabTopology;
  /** The lab this one is a copy of (e.g. "Save a copy" of a shared lab). */
  parent_id?: string;
  /** One of the caller's folders; null or absent: at the top. */
  folder?: string | null;
}): Promise<Lab> {
  return apiFetch<Lab>("/labs/labs/", { method: "POST", body: JSON.stringify(data) });
}

export async function updateLab(
  id: string,
  changes: Partial<{ name: string; description: string; topology: LabTopology }>,
): Promise<Lab> {
  return apiFetch<Lab>(`/labs/labs/${id}/`, { method: "PATCH", body: JSON.stringify(changes) });
}

export async function deleteLab(id: string): Promise<void> {
  return apiFetch<void>(`/labs/labs/${id}/`, { method: "DELETE" });
}

/**
 * The canvas as it should be stored: drops React Flow's transient UI state
 * (selection, dragging, measured sizes) so saving after merely clicking a
 * node does not count as a change.
 */
export function canvasForSaving(nodes: DeviceNode[], edges: Edge[]): LabTopology {
  return {
    nodes: nodes.map(({ id, type, position, data }) => ({ id, type, position, data }) as DeviceNode),
    edges: edges.map(({ id, source, target, sourceHandle, targetHandle, type, data }) =>
      ({ id, source, target, sourceHandle, targetHandle, type, data }) as Edge),
  };
}

/** True when the id looks like a saved-lab UUID (curated labs use slugs). */
export function isLabId(value: string | null): value is string {
  return !!value && /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}

/** Move one of your labs into a folder (null: to the top).  Keeps its modified time. */
export async function moveLab(id: string, folder: string | null): Promise<Lab> {
  return apiFetch<Lab>(`/labs/labs/${id}/`, { method: "PATCH", body: JSON.stringify({ folder }) });
}

// ── Folders ───────────────────────────────────────────────────────────────────

/** A folder in the caller's labs; ``parent`` is null at the top. */
export interface LabFolder {
  id: string;
  name: string;
  parent: string | null;
  created_at: string;
  updated_at: string;
}

/** Every folder of the caller's, as a flat list (``parent`` makes the tree). */
export async function listFolders(): Promise<LabFolder[]> {
  return apiFetch<LabFolder[]>("/labs/folders/");
}

export async function createFolder(name: string, parent: string | null): Promise<LabFolder> {
  return apiFetch<LabFolder>("/labs/folders/", { method: "POST", body: JSON.stringify({ name, parent }) });
}

export async function updateFolder(
  id: string, changes: Partial<{ name: string; parent: string | null }>,
): Promise<LabFolder> {
  return apiFetch<LabFolder>(`/labs/folders/${id}/`, { method: "PATCH", body: JSON.stringify(changes) });
}

/** Delete a folder; its labs and folders move up to its parent. */
export async function deleteFolder(id: string): Promise<void> {
  return apiFetch<void>(`/labs/folders/${id}/`, { method: "DELETE" });
}

/** Human-readable message from an API error. */
export function labErrorText(err: unknown): string {
  const e = (err as { error?: { message?: string; detail?: Record<string, unknown> } })?.error;
  if (!e) return "Could not reach the server.";
  if (e.detail) {
    const first = Object.values(e.detail).flat()[0];
    if (first) return String(first);
  }
  return e.message ?? "Request failed.";
}
