/**
 * Notifications client for /api/v1/notifications/.
 *
 * The API only ever returns the signed-in user's own notifications.
 */

import { apiFetch } from "./api";
import type { PaginatedResponse } from "@/types/api";

export type NotificationKind =
  | "course_added"
  | "student_joined"
  | "assignment_published"
  | "work_turned_in"
  | "work_returned"
  | "extension_granted"
  | "announcement"
  | "exam_published"
  | "exam_submitted"
  | "exam_allowance"
  | "exam_points"
  | "question_review"
  | "question_reviewed"
  | "lab_reset";

export interface AppNotification {
  id: string;
  kind: NotificationKind;
  title: string;
  body: string;
  /** A path in this app, e.g. "/courses/<id>"; may be empty. */
  link: string;
  actor_name: string | null;
  /** How many people a grouped notification covers ("3 students turned in…"). */
  count: number;
  created_at: string;
  read_at: string | null;
  read: boolean;
}

export interface NotificationSummary {
  unread: number;
  /** When the newest unread one arrived; null when there are none. */
  latest_at: string | null;
}

export function listNotifications(
  { page = 1, unread = false }: { page?: number; unread?: boolean } = {},
): Promise<PaginatedResponse<AppNotification>> {
  const params = new URLSearchParams();
  if (page > 1) params.set("page", String(page));
  if (unread) params.set("unread", "1");
  const query = params.toString();
  return apiFetch<PaginatedResponse<AppNotification>>(`/notifications/${query ? `?${query}` : ""}`);
}

export function notificationSummary(): Promise<NotificationSummary> {
  return apiFetch<NotificationSummary>("/notifications/summary/");
}

export function markRead(id: string): Promise<AppNotification> {
  return apiFetch<AppNotification>(`/notifications/${id}/read/`, { method: "POST" });
}

export function markAllRead(): Promise<{ updated: number }> {
  return apiFetch<{ updated: number }>("/notifications/read-all/", { method: "POST" });
}

/** "just now", "5 min ago", "3 hours ago", "yesterday"; a date after a week. */
export function timeAgo(iso: string, now = Date.now()): string {
  const diff = now - new Date(iso).getTime();
  if (diff < 60_000) return "just now";
  const fmt = new Intl.RelativeTimeFormat(undefined, { numeric: "auto", style: "short" });
  if (diff < 3_600_000) return fmt.format(-Math.floor(diff / 60_000), "minute");
  if (diff < 86_400_000) return fmt.format(-Math.floor(diff / 3_600_000), "hour");
  if (diff < 7 * 86_400_000) return fmt.format(-Math.floor(diff / 86_400_000), "day");
  return new Date(iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });
}
