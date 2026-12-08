/**
 * Administrator user-management client for /api/v1/users/.
 *
 * Every endpoint requires an administrator; the API returns 403 otherwise.
 */

import { apiFetch } from "./api";
import type {
  AccountStatus,
  AdminUser,
  APIError,
  PaginatedResponse,
  Role,
} from "@/types/api";

export interface UserFilters {
  search?: string;
  role?: Role | "";
  status?: AccountStatus | "";
  /** A course id (its students) or "none" (students in no course). */
  course?: string;
  page?: number;
}

/** One account a bulk action left alone, and why. */
export interface BulkSkip {
  id: string;
  email: string | null;
  reason: string;
}

export interface BulkStatusResult {
  status: "active" | "suspended";
  updated: number;
  unchanged: number;
  skipped: BulkSkip[];
}

export async function listUsers(filters: UserFilters = {}): Promise<PaginatedResponse<AdminUser>> {
  const params = new URLSearchParams();
  if (filters.search) params.set("search", filters.search);
  if (filters.role) params.set("role", filters.role);
  if (filters.status) params.set("status", filters.status);
  if (filters.course) params.set("course", filters.course);
  if (filters.page && filters.page > 1) params.set("page", String(filters.page));
  const query = params.toString();
  return apiFetch<PaginatedResponse<AdminUser>>(`/users/${query ? `?${query}` : ""}`);
}

/** Account counts for the Users page (GET /users/summary/). */
export interface UserSummary {
  total: number;
  roles: Record<Role, number>;
  statuses: Record<AccountStatus, number>;
  /** Students in no course. */
  no_course: number;
}

export function getUserSummary(): Promise<UserSummary> {
  return apiFetch<UserSummary>("/users/summary/");
}

export async function updateUser(
  id: string,
  changes: Partial<Pick<AdminUser, "first_name" | "last_name" | "role" | "status">>,
): Promise<AdminUser> {
  return apiFetch<AdminUser>(`/users/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(changes),
  });
}

/** Activate or deactivate many accounts; your own is always skipped. */
export function bulkSetStatus(userIds: string[], status: "active" | "suspended"): Promise<BulkStatusResult> {
  return apiFetch<BulkStatusResult>("/users/bulk-status/", {
    method: "POST",
    body: JSON.stringify({ user_ids: userIds, status }),
  });
}

/**
 * Create an account: with a password the administrator shares, or with
 * `invite: true` (no password) to email the user a link to set their own.
 */
export async function createUser(data: {
  email: string;
  first_name: string;
  last_name: string;
  role: Role;
  password?: string;
  invite?: boolean;
}): Promise<AdminUser & { invite_email_status?: "queued" | "sent" | "failed" }> {
  return apiFetch("/users/", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

/** Email an invited account its invitation again; the previous link stops working. */
export function resendInvite(id: string): Promise<{ email_status: "queued" | "sent" | "failed" }> {
  return apiFetch(`/users/${id}/invite/`, { method: "POST" });
}

/**
 * Change another person's sign-in email and/or set them a new password.  A
 * new password signs them out everywhere (and activates an invited
 * account); ``notify`` emails them about it, never with the password.
 */
export function changeCredentials(
  id: string,
  changes: { email?: string; password?: string; notify: boolean },
): Promise<AdminUser & { notified: string[] }> {
  return apiFetch(`/users/${id}/credentials/`, { method: "POST", body: JSON.stringify(changes) });
}

/** Email an active account a link to choose a new password (valid for an hour). */
export function sendResetLink(id: string): Promise<{ email_status: "queued" | "sent" | "failed" }> {
  return apiFetch(`/users/${id}/reset-link/`, { method: "POST" });
}

/** Human-readable message from an API error (field errors included). */
export function errorText(err: unknown): string {
  const body = err as Partial<APIError> | undefined;
  const error = body?.error;
  if (!error) return "Something went wrong. Is the API server running?";
  if (error.detail) {
    const messages = Object.values(error.detail).flat().map(String);
    if (messages.length) return messages.join(" ");
  }
  return error.message;
}

/** Field → first message, for showing errors next to form inputs. */
export function fieldErrors(err: unknown): Record<string, string> {
  const detail = (err as Partial<APIError> | undefined)?.error?.detail ?? {};
  return Object.fromEntries(
    Object.entries(detail).map(([field, msgs]) => [field, String([msgs].flat()[0])]),
  );
}

// ---------------------------------------------------------------------------
// CSV import — POST /users/import/
// ---------------------------------------------------------------------------

export interface ImportRow {
  row: number;
  email: string;
  first_name: string;
  last_name: string;
  role: Role;
  result: "new" | "existing" | "error";
  /** Only when a course was chosen. */
  course: "enrol" | "already" | "skip" | null;
  errors: string[];
  notes: string[];
}

export interface ImportResult {
  committed: boolean;
  course: { id: string; name: string } | null;
  ignored_columns: string[];
  summary: { total: number; new: number; existing: number; errors: number; enrol: number };
  /** After an import with invitations: how the emails went. */
  invites: { queued: number; sent: number; failed: number } | null;
  rows: ImportRow[];
}

/** Check (commit false) or import (commit true) a CSV of people. */
export function importUsers(file: File, options: {
  commit: boolean;
  sendInvites: boolean;
  defaultRole: Role;
  courseId?: string;
}): Promise<ImportResult> {
  const body = new FormData();
  body.append("file", file);
  body.append("commit", String(options.commit));
  body.append("send_invites", String(options.sendInvites));
  body.append("default_role", options.defaultRole);
  if (options.courseId) body.append("course_id", options.courseId);
  return apiFetch("/users/import/", { method: "POST", body });
}
