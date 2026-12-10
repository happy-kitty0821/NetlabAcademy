/** Client for GET /api/v1/courses/dashboard/: what needs attention, by role. */

import { apiFetch } from "./api";
import type { SubmissionState, SubmissionStatus } from "./assignments-api";
import type { Role } from "@/types/api";

interface CourseRef { id: string; name: string; code: string }

interface AssignmentRef {
  id: string;
  title: string;
  course: CourseRef;
  due_at: string | null;
  points: number;
}

export interface DashboardCourse extends CourseRef {
  student_count: number;
  /** You teach it (otherwise you're enrolled in it). */
  teaching: boolean;
  instructor: string;
}

export interface TodoItem extends AssignmentRef { state: SubmissionState }

export interface ExamItem {
  id: string;
  title: string;
  course: { id: string; name: string };
  state: "in_progress" | "open" | "upcoming";
  opens_at: string | null;
  closes_at: string | null;
  time_limit: number | null;
  question_count: number;
  graded: boolean;
  points: number;
}

export interface GradeItem extends AssignmentRef {
  grade: number | null;
  returned_at: string;
  /** "submitted" again after a return, or still "returned". */
  status: SubmissionStatus;
}

export interface ReviewItem extends AssignmentRef {
  students: number;
  turned_in: number;
  returned: number;
  oldest_turned_in_at: string | null;
}

export interface AdminStats {
  users: number;
  students: number;
  instructors: number;
  admins: number;
  /** Invited, suspended or archived. */
  inactive: number;
  suspended: number;
  courses: number;
  unenrolled_students: number;
  assignments: number;
  awaiting_review: number;
}

export interface Dashboard {
  role: Role;
  courses: DashboardCourse[];
  /** Students. */
  todo: TodoItem[];
  todo_count: number;
  /** Students: exams under way, open or opening later. */
  exams: ExamItem[];
  recent_grades: GradeItem[];
  /** Instructors (and admins who teach). */
  to_review: ReviewItem[];
  to_review_count: number;
  upcoming: ReviewItem[];
  /** Admins only. */
  stats: AdminStats | null;
}

export function getDashboard(): Promise<Dashboard> {
  return apiFetch<Dashboard>("/courses/dashboard/");
}
