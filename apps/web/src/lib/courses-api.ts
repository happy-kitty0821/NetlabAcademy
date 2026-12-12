/**
 * Courses and enrolment client for /api/v1/courses/.
 *
 * The API decides who may do what: a course's instructor and administrators
 * manage it, its students can only see it, and anyone else gets 404.
 */

import { apiFetch } from "./api";
import { listUsers, type BulkSkip } from "./users-api";
import type { AdminUser, PaginatedResponse, Role } from "@/types/api";

export type CourseStatus = "active" | "archived";

export interface CoursePerson {
  id: string;
  full_name: string;
  email: string;
  role: Role;
}

export interface Course {
  id: string;
  name: string;
  /** Optional short label such as "NET101". */
  code: string;
  description: string;
  status: CourseStatus;
  join_enabled: boolean;
  /** Only sent to people who can manage the course. */
  join_code: string | null;
  instructor: CoursePerson;
  /** Instructors who teach the course alongside its instructor, oldest first. */
  co_instructors: CoursePerson[];
  student_count: number;
  /** The instructor, a co-instructor or an administrator. */
  can_manage: boolean;
  /** The instructor or an administrator: may delete the course and choose co-instructors. */
  can_administer: boolean;
  /** When the signed-in student joined; null for everyone else. */
  joined_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface CourseMember {
  id: string;
  full_name: string;
  email: string;
  status: string;
  joined_at: string;
  /** Who added the student; null when they joined with the code. */
  added_by: string | null;
}

export interface CoInstructor {
  id: string;
  full_name: string;
  email: string;
  role: Role;
  added_at: string;
}

export interface CourseInput {
  name: string;
  code?: string;
  description?: string;
  /** Administrators only: who teaches the course. */
  instructor_id?: string;
}

export interface CourseStats {
  courses: number;
  active: number;
  archived: number;
  instructors: number;
  enrollments: number;
  students: number;
}

export interface AdminCourseFilters {
  search?: string;
  status?: CourseStatus | "";
  instructor?: string;
  page?: number;
}

export function listCourses(status?: CourseStatus): Promise<Course[]> {
  return apiFetch<Course[]>(`/courses/${status ? `?status=${status}` : ""}`);
}

export function getCourse(id: string): Promise<Course> {
  return apiFetch<Course>(`/courses/${id}/`);
}

export function createCourse(data: CourseInput): Promise<Course> {
  return apiFetch<Course>("/courses/", { method: "POST", body: JSON.stringify(data) });
}

export function updateCourse(
  id: string,
  changes: Partial<CourseInput & { status: CourseStatus; join_enabled: boolean }>,
): Promise<Course> {
  return apiFetch<Course>(`/courses/${id}/`, { method: "PATCH", body: JSON.stringify(changes) });
}

export function deleteCourse(id: string): Promise<void> {
  return apiFetch<void>(`/courses/${id}/`, { method: "DELETE" });
}

export function joinCourse(code: string): Promise<Course> {
  return apiFetch<Course>("/courses/join/", { method: "POST", body: JSON.stringify({ code }) });
}

export function newJoinCode(id: string): Promise<{ join_code: string }> {
  return apiFetch<{ join_code: string }>(`/courses/${id}/join-code/`, { method: "POST" });
}

export function listMembers(id: string): Promise<CourseMember[]> {
  return apiFetch<CourseMember[]>(`/courses/${id}/members/`);
}

export function addMember(id: string, email: string): Promise<CourseMember> {
  return apiFetch<CourseMember>(`/courses/${id}/members/`, {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}

/** Remove a student; a student passing their own id leaves the course. */
export function removeMember(id: string, userId: string): Promise<void> {
  return apiFetch<void>(`/courses/${id}/members/${userId}/`, { method: "DELETE" });
}

export function addCoInstructor(id: string, email: string): Promise<CoInstructor> {
  return apiFetch<CoInstructor>(`/courses/${id}/co-instructors/`, {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}

/** Remove a co-instructor; a co-instructor passing their own id leaves the course. */
export function removeCoInstructor(id: string, userId: string): Promise<void> {
  return apiFetch<void>(`/courses/${id}/co-instructors/${userId}/`, { method: "DELETE" });
}

export function listAllCourses(filters: AdminCourseFilters = {}): Promise<PaginatedResponse<Course>> {
  const params = new URLSearchParams();
  if (filters.search) params.set("search", filters.search);
  if (filters.status) params.set("status", filters.status);
  if (filters.instructor) params.set("instructor", filters.instructor);
  if (filters.page && filters.page > 1) params.set("page", String(filters.page));
  const query = params.toString();
  return apiFetch<PaginatedResponse<Course>>(`/courses/admin/${query ? `?${query}` : ""}`);
}

/** Every course, all pages, active ones first (admins only). */
export async function listEveryCourse(): Promise<Course[]> {
  const courses: Course[] = [];
  for (let page = 1; ; page++) {
    const res = await listAllCourses({ page });
    courses.push(...res.results);
    if (!res.next) break;
  }
  return courses.sort((a, b) =>
    (a.status === b.status ? 0 : a.status === "active" ? -1 : 1) || courseLabel(a).localeCompare(courseLabel(b)));
}

/** "NET101 · CCNA 1", or just the name when there's no code. */
export function courseLabel(course: { name: string; code: string }): string {
  return course.code ? `${course.code} · ${course.name}` : course.name;
}

type CourseRef = { id: string; name: string; code: string };

export interface BulkEnrolResult {
  course: CourseRef;
  from_course: CourseRef | null;
  enrolled: number;
  already_enrolled: number;
  removed: number;
  skipped: BulkSkip[];
}

/**
 * Enrol many students in a course (admins only).  With ``fromCourseId`` they
 * are moved: removed from that course too.
 */
export function bulkEnrol(studentIds: string[], courseId: string, fromCourseId?: string | null): Promise<BulkEnrolResult> {
  return apiFetch<BulkEnrolResult>("/courses/admin/enrol/", {
    method: "POST",
    body: JSON.stringify({
      student_ids: studentIds, course_id: courseId, from_course_id: fromCourseId ?? null,
    }),
  });
}

export function courseStats(): Promise<CourseStats> {
  return apiFetch<CourseStats>("/courses/admin/stats/");
}

/** Every active instructor and administrator, for "who teaches this" (admins only). */
export async function listTeachers(): Promise<AdminUser[]> {
  const people: AdminUser[] = [];
  for (const role of ["instructor", "admin"] as const) {
    for (let page = 1; ; page++) {
      const res = await listUsers({ role, status: "active", page });
      people.push(...res.results);
      if (!res.next) break;
    }
  }
  return people.sort((a, b) => (a.full_name || a.email).localeCompare(b.full_name || b.email));
}

/** "ABCDEFGH" → "ABCD-EFGH", easier to read out and type. */
export function formatJoinCode(code: string): string {
  return code.length === 8 ? `${code.slice(0, 4)}-${code.slice(4)}` : code;
}

/** Full link that opens the join page with the code filled in. */
export function joinLink(code: string): string {
  const origin = typeof window === "undefined" ? "" : window.location.origin;
  return `${origin}/courses/join?code=${encodeURIComponent(code)}`;
}

export function formatDate(iso: string | null): string {
  if (!iso) return "—";
  return new Date(iso).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

/** A stable accent hue per course so its card and header are recognisable. */
export function courseHue(id: string): number {
  let h = 0;
  for (const ch of id) h = (h * 31 + ch.charCodeAt(0)) % 360;
  return h;
}

/**
 * Put text on the clipboard.  Falls back to a hidden textarea where the
 * Clipboard API is missing or refused (plain-HTTP sites, embedded browsers).
 */
export async function copyText(text: string): Promise<void> {
  try {
    await navigator.clipboard.writeText(text);
    return;
  } catch {
    // fall through to the older way
  }
  const area = document.createElement("textarea");
  area.value = text;
  area.setAttribute("readonly", "");
  area.style.position = "fixed";
  area.style.opacity = "0";
  document.body.appendChild(area);
  area.select();
  const ok = document.execCommand("copy");
  area.remove();
  if (!ok) throw new Error("copy refused");
}
