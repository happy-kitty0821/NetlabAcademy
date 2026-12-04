/**
 * Course announcements: /api/v1/courses/<id>/announcements/.
 * Everyone in the course reads them; its managers post, edit and delete.
 */

import { apiFetch } from "./api";
import type { CoursePerson } from "./courses-api";

export interface Announcement {
  id: string;
  title: string;
  body: string;
  author: CoursePerson | null;
  edited: boolean;
  created_at: string;
  updated_at: string;
}

export interface AnnouncementInput {
  title: string;
  body: string;
}

export function listAnnouncements(courseId: string): Promise<Announcement[]> {
  return apiFetch<Announcement[]>(`/courses/${courseId}/announcements/`);
}

export function postAnnouncement(courseId: string, data: AnnouncementInput): Promise<Announcement> {
  return apiFetch<Announcement>(`/courses/${courseId}/announcements/`, {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function updateAnnouncement(id: string, data: Partial<AnnouncementInput>): Promise<Announcement> {
  return apiFetch<Announcement>(`/courses/announcements/${id}/`, {
    method: "PATCH",
    body: JSON.stringify(data),
  });
}

export function deleteAnnouncement(id: string): Promise<void> {
  return apiFetch<void>(`/courses/announcements/${id}/`, { method: "DELETE" });
}
