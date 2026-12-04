"use client";

/**
 * /courses — the courses you teach (instructors, admins) or are enrolled in
 * (students).  Instructors create courses here; students join with a code.
 */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { BookOpen, KeyRound, Plus, Settings2 } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useAuth } from "@/lib/auth-context";
import { listCourses, type Course, type CourseStatus } from "@/lib/courses-api";
import { errorText } from "@/lib/users-api";
import { CourseCard } from "./CourseCard";
import { CourseFormDialog, JoinCourseDialog } from "./CourseDialogs";

export function CoursesHome() {
  const { user } = useAuth();
  const router = useRouter();
  const [tab, setTab] = useState<CourseStatus>("active");
  const [courses, setCourses] = useState<Course[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dialog, setDialog] = useState<"create" | "join" | null>(null);

  const isStudent = user?.role === "student";
  const isAdmin = user?.role === "admin";

  const load = useCallback(async () => {
    setError(null);
    try {
      setCourses(await listCourses());
    } catch (err) {
      setError(errorText(err));
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const shown = (courses ?? []).filter((c) => c.status === tab);
  const archivedCount = (courses ?? []).filter((c) => c.status === "archived").length;

  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-xl font-semibold text-fg">Courses</h1>
          <p className="mt-1 text-sm text-fg-muted">
            {isStudent ? "Courses you're enrolled in." : "Courses you teach, their students and join codes."}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {isAdmin && (
            <Button as="a" variant="secondary" href="/admin/courses">
              <Settings2 size={14} aria-hidden="true" /> Manage all courses
            </Button>
          )}
          {isStudent ? (
            <Button onClick={() => setDialog("join")}>
              <KeyRound size={14} aria-hidden="true" /> Join a course
            </Button>
          ) : user && (
            <Button onClick={() => setDialog("create")}>
              <Plus size={14} aria-hidden="true" /> New course
            </Button>
          )}
        </div>
      </div>

      {(archivedCount > 0 || tab === "archived") && (
        <div role="tablist" aria-label="Course status" className="inline-flex rounded-lg border border-line bg-overlay p-0.5">
          {(["active", "archived"] as const).map((t) => (
            <button key={t} role="tab" aria-selected={tab === t} onClick={() => setTab(t)}
              className={"rounded-md px-3 py-1 text-xs font-medium capitalize transition-colors " +
                (tab === t ? "bg-panel text-fg shadow-sm" : "text-fg-muted hover:text-fg")}>
              {t}{t === "archived" ? ` (${archivedCount})` : ""}
            </button>
          ))}
        </div>
      )}

      {error ? (
        <div role="alert" className="rounded-lg border border-danger/30 bg-danger/5 px-4 py-6 text-center text-sm text-danger">
          {error} <button className="underline" onClick={() => void load()}>Retry</button>
        </div>
      ) : courses === null ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true">
          {[0, 1, 2].map((i) => <div key={i} className="h-44 animate-pulse rounded-xl bg-overlay" />)}
        </div>
      ) : shown.length === 0 ? (
        <EmptyState
          archived={tab === "archived"}
          isStudent={isStudent}
          onAction={() => setDialog(isStudent ? "join" : "create")}
        />
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3">
          {shown.map((c) => <CourseCard key={c.id} course={c} />)}
        </div>
      )}

      {dialog === "create" && (
        <CourseFormDialog
          onClose={() => setDialog(null)}
          onSaved={(course) => router.push(`/courses/${course.id}`)}
        />
      )}
      {dialog === "join" && (
        <JoinCourseDialog
          onClose={() => setDialog(null)}
          onJoined={(course) => router.push(`/courses/${course.id}`)}
        />
      )}
    </div>
  );
}

function EmptyState({ archived, isStudent, onAction }: {
  archived: boolean; isStudent: boolean; onAction: () => void;
}) {
  if (archived) {
    return <p className="py-10 text-center text-sm text-fg-muted">No archived courses.</p>;
  }
  return (
    <div className="flex flex-col items-center gap-3 rounded-xl border border-dashed border-line px-6 py-14 text-center">
      <div className="flex h-12 w-12 items-center justify-center rounded-xl bg-accent-subtle" aria-hidden="true">
        {isStudent ? <KeyRound size={20} className="text-accent" /> : <BookOpen size={20} className="text-accent" />}
      </div>
      <div>
        <p className="text-sm font-medium text-fg">
          {isStudent ? "You're not in any course yet" : "You don't teach any courses yet"}
        </p>
        <p className="mx-auto mt-1 max-w-sm text-xs text-fg-muted">
          {isStudent
            ? "Ask your instructor for the course's join code, or for an invite link."
            : "Create a course, then share its join code with your students."}
        </p>
      </div>
      <Button size="sm" onClick={onAction}>
        {isStudent ? "Join with a code" : "Create a course"}
      </Button>
      {isStudent && (
        <p className="text-[11px] text-fg-subtle">
          Got a link? Open it and you&apos;ll land on the <Link href="/courses/join" className="underline">join page</Link>.
        </p>
      )}
    </div>
  );
}
