"use client";

/**
 * /courses — the courses you teach (instructors, admins) or are enrolled in
 * (students).  Instructors create courses here; students join with a code.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { BookOpen, KeyRound, Plus, Search, Settings2, Users, X } from "lucide-react";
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
  const [query, setQuery] = useState("");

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

  const inTab = useMemo(() => (courses ?? []).filter((c) => c.status === tab), [courses, tab]);
  const q = query.trim().toLowerCase();
  const shown = q
    ? inTab.filter((c) => [c.name, c.code, c.description, c.instructor.full_name].some((s) => s?.toLowerCase().includes(q)))
    : inTab;
  const archivedCount = (courses ?? []).filter((c) => c.status === "archived").length;
  const active = (courses ?? []).filter((c) => c.status === "active");
  const students = active.reduce((n, c) => n + (c.can_manage ? c.student_count : 0), 0);

  return (
    <div className="mx-auto max-w-5xl space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-semibold tracking-tight text-fg">Courses</h1>
          <p className="mt-1 flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-fg-muted">
            {courses === null ? (isStudent ? "Courses you're enrolled in." : "Courses you teach, their students and join codes.") : (
              <>
                <span className="inline-flex items-center gap-1.5">
                  <BookOpen size={14} className="text-accent" aria-hidden="true" />
                  {active.length} active {active.length === 1 ? "course" : "courses"}
                </span>
                {!isStudent && (
                  <span className="inline-flex items-center gap-1.5">
                    <Users size={14} className="text-ok" aria-hidden="true" />
                    {students} {students === 1 ? "student" : "students"}
                  </span>
                )}
              </>
            )}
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

      {(courses?.length ?? 0) > 0 && (
      <div className="flex flex-wrap items-center gap-3">
        <label className="relative min-w-0 flex-1 sm:max-w-xs">
          <span className="sr-only">Search courses</span>
          <Search size={14} aria-hidden="true" className="pointer-events-none absolute left-3 top-1/2 -translate-y-1/2 text-fg-subtle" />
          <input type="search" value={query} onChange={(e) => setQuery(e.target.value)}
            placeholder="Search by name, code or instructor"
            className="w-full rounded-md border border-line bg-panel py-2 pl-9 pr-8 text-sm text-fg placeholder:text-fg-subtle focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent" />
          {query && (
            <button type="button" aria-label="Clear the search" onClick={() => setQuery("")}
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded p-0.5 text-fg-subtle hover:text-fg">
              <X size={13} />
            </button>
          )}
        </label>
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
      </div>
      )}

      {error ? (
        <div role="alert" className="rounded-lg border border-danger/30 bg-danger/5 px-4 py-6 text-center text-sm text-danger">
          {error} <button className="underline" onClick={() => void load()}>Retry</button>
        </div>
      ) : courses === null ? (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-busy="true">
          {[0, 1, 2].map((i) => <div key={i} className="h-56 animate-pulse rounded-xl bg-overlay" />)}
        </div>
      ) : q && shown.length === 0 && inTab.length > 0 ? (
        <p className="rounded-xl border border-dashed border-line py-10 text-center text-sm text-fg-muted">
          No course matches &ldquo;{query.trim()}&rdquo;.{" "}
          <button type="button" className="text-accent underline" onClick={() => setQuery("")}>Clear the search</button>
        </p>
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
