"use client";

/**
 * Administrator course management backed by /api/v1/courses/admin/.
 *
 * - Headline numbers: courses, enrolments, students, instructors.
 * - Every course, searchable and filterable by status and instructor.
 * - Hand a course to another instructor, archive / restore, or delete it.
 * - Create a course for any instructor.
 *
 * Opening a course leads to its page, where an administrator has the same
 * controls as its instructor (students, join code, details).
 */

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import {
  Archive, ArchiveRestore, BookOpen, GraduationCap, Plus, Search, ShieldAlert,
  Trash2, UserRound, UserRoundCog, Users,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card, CardBody } from "@/components/ui/Card";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { CourseFormDialog } from "@/components/courses/CourseDialogs";
import { useAuth } from "@/lib/auth-context";
import {
  courseHue, courseStats, deleteCourse, formatDate, formatJoinCode, listAllCourses,
  listTeachers, updateCourse, type AdminCourseFilters, type Course, type CourseStats,
  type CourseStatus,
} from "@/lib/courses-api";
import { errorText } from "@/lib/users-api";
import type { AdminUser } from "@/types/api";

const PAGE_SIZE = 20;

const selectClass =
  "px-2 py-1.5 text-sm rounded-md bg-panel text-fg " +
  "border border-line focus:outline-none focus:border-accent " +
  "disabled:opacity-60 disabled:cursor-not-allowed";

type Notice = { kind: "ok" | "error"; text: string } | null;

export function CoursesAdmin() {
  const { user: me, isLoading: authLoading } = useAuth();
  const confirm = useConfirm();
  const isAdmin = me?.role === "admin";

  const [filters, setFilters] = useState<AdminCourseFilters>({ search: "", status: "", instructor: "", page: 1 });
  const [searchInput, setSearchInput] = useState("");
  const [courses, setCourses] = useState<Course[]>([]);
  const [count, setCount] = useState(0);
  const [stats, setStats] = useState<CourseStats | null>(null);
  const [teachers, setTeachers] = useState<AdminUser[] | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setLoadError(null);
    try {
      const [page, totals] = await Promise.all([listAllCourses(filters), courseStats()]);
      setCourses(page.results);
      setCount(page.count);
      setStats(totals);
    } catch (err) {
      setLoadError(errorText(err));
    } finally {
      setLoading(false);
    }
  }, [filters]);

  useEffect(() => { if (isAdmin) void load(); }, [isAdmin, load]);

  useEffect(() => {
    if (!isAdmin) return;
    listTeachers().then(setTeachers).catch(() => setTeachers([]));
  }, [isAdmin]);

  // Debounce the search box into the filters.
  useEffect(() => {
    const t = setTimeout(() => {
      setFilters((f) => (f.search === searchInput ? f : { ...f, search: searchInput, page: 1 }));
    }, 300);
    return () => clearTimeout(t);
  }, [searchInput]);

  async function save(course: Course, changes: Parameters<typeof updateCourse>[1], done: string) {
    setSavingId(course.id);
    setNotice(null);
    try {
      const updated = await updateCourse(course.id, changes);
      setCourses((list) => list.map((c) => (c.id === updated.id ? updated : c)));
      setNotice({ kind: "ok", text: done });
      setStats(await courseStats());
    } catch (err) {
      setNotice({ kind: "error", text: `Could not update ${course.name}: ${errorText(err)}` });
    } finally {
      setSavingId(null);
    }
  }

  async function reassign(course: Course, teacherId: string) {
    const teacher = teachers?.find((t) => t.id === teacherId);
    if (!teacher || teacherId === course.instructor.id) return;
    const ok = await confirm({
      title: `Hand ${course.name} to ${teacher.full_name || teacher.email}?`,
      message: "The new instructor manages the course, its students and join code. The current instructor loses access to it.",
      confirmLabel: "Change instructor",
      tone: "accent",
      from: { label: course.instructor.full_name || course.instructor.email, icon: UserRound },
      to: { label: teacher.full_name || teacher.email, icon: UserRoundCog },
      details: [
        { label: "Course", value: course.code || course.name },
        { label: "Students", value: course.student_count },
      ],
      log: `%COURSE-5-OWNER_CHANGE: ${course.code || course.name} ${course.instructor.email} -> ${teacher.email}`,
    });
    if (ok) await save(course, { instructor_id: teacherId }, `${course.name} is now taught by ${teacher.full_name || teacher.email}.`);
  }

  async function archive(course: Course) {
    if (course.status === "archived") {
      await save(course, { status: "active" }, `Restored ${course.name}.`);
      return;
    }
    const ok = await confirm({
      title: `Archive ${course.name}?`,
      message: "Students keep access, but no one new can join. It can be restored at any time.",
      confirmLabel: "Archive course",
      tone: "warning",
      from: { label: course.code || course.name, icon: BookOpen },
      to: { label: "Archived", icon: Archive },
      details: [{ label: "Students", value: course.student_count }],
      log: `%COURSE-5-ARCHIVE: ${course.code || course.name} moved to archive`,
    });
    if (ok) await save(course, { status: "archived" }, `Archived ${course.name}.`);
  }

  async function remove(course: Course) {
    const ok = await confirm({
      title: `Delete ${course.name}?`,
      message: `The course and its student list are deleted for good. ${course.instructor.full_name || "Its instructor"} and the students keep their own labs.`,
      confirmLabel: "Delete course",
      tone: "danger",
      from: { label: course.code || course.name, icon: BookOpen },
      to: { label: "Deleted", icon: Trash2 },
      details: [
        { label: "Instructor", value: course.instructor.full_name || course.instructor.email },
        { label: "Students enrolled", value: course.student_count },
      ],
      log: `%COURSE-3-DELETE: ${course.code || course.name} and ${course.student_count} enrolment(s) will be removed`,
    });
    if (!ok) return;
    setSavingId(course.id);
    setNotice(null);
    try {
      await deleteCourse(course.id);
      setNotice({ kind: "ok", text: `Deleted ${course.name}.` });
      // Step back a page if this emptied the last one.
      if (courses.length === 1 && (filters.page ?? 1) > 1) {
        setFilters((f) => ({ ...f, page: (f.page ?? 1) - 1 }));
      } else {
        await load();
      }
    } catch (err) {
      setNotice({ kind: "error", text: `Could not delete ${course.name}: ${errorText(err)}` });
    } finally {
      setSavingId(null);
    }
  }

  if (authLoading) return null;

  if (!isAdmin) {
    return (
      <Card>
        <CardBody>
          <div className="flex flex-col items-center gap-2 py-10 text-center">
            <ShieldAlert size={20} className="text-warn" aria-hidden="true" />
            <p className="text-sm font-medium text-fg">Administrator access required</p>
            <p className="text-xs text-fg-muted">Only platform administrators can manage every course.</p>
          </div>
        </CardBody>
      </Card>
    );
  }

  const pages = Math.max(1, Math.ceil(count / PAGE_SIZE));
  const page = filters.page ?? 1;
  const filtered = Boolean(filters.search || filters.status || filters.instructor);

  return (
    <div className="space-y-4">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-fg">Course Management</h1>
          <p className="mt-1 text-sm text-fg-muted">Every course on the platform, who teaches it and who&apos;s in it.</p>
        </div>
        <Button onClick={() => setCreating(true)} disabled={teachers === null}>
          <Plus size={14} aria-hidden="true" /> New course
        </Button>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <StatTile icon={BookOpen} label="Courses" value={stats?.courses}
          sub={stats ? `${stats.active} active · ${stats.archived} archived` : undefined} />
        <StatTile icon={Users} label="Enrolments" value={stats?.enrollments} sub="Student places across courses" />
        <StatTile icon={GraduationCap} label="Students enrolled" value={stats?.students} sub="In at least one course" />
        <StatTile icon={UserRound} label="Instructors teaching" value={stats?.instructors} sub="With at least one course" />
      </div>

      {notice && (
        <div role={notice.kind === "error" ? "alert" : "status"}
          className={"text-sm rounded-md px-3 py-2 border " +
            (notice.kind === "error" ? "text-danger border-danger bg-danger/5" : "text-ok border-ok bg-ok/5")}>
          {notice.text}
        </div>
      )}

      <Card>
        <CardBody className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <label className="relative flex-1 min-w-[200px]">
              <span className="sr-only">Search courses</span>
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
              <input value={searchInput} onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search course, code or instructor" className={selectClass + " w-full pl-8"} />
            </label>
            <label>
              <span className="sr-only">Filter by status</span>
              <select value={filters.status}
                onChange={(e) => setFilters((f) => ({ ...f, status: e.target.value as CourseStatus | "", page: 1 }))}
                className={selectClass}>
                <option value="">All statuses</option>
                <option value="active">Active</option>
                <option value="archived">Archived</option>
              </select>
            </label>
            <label>
              <span className="sr-only">Filter by instructor</span>
              <select value={filters.instructor}
                onChange={(e) => setFilters((f) => ({ ...f, instructor: e.target.value, page: 1 }))}
                className={selectClass + " max-w-[14rem]"}>
                <option value="">All instructors</option>
                {(teachers ?? []).map((t) => <option key={t.id} value={t.id}>{t.full_name || t.email}</option>)}
              </select>
            </label>
          </div>

          {loadError ? (
            <div role="alert" className="text-sm text-danger py-6 text-center">
              {loadError} <button className="underline" onClick={() => void load()}>Retry</button>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs uppercase tracking-wide text-fg-muted border-b border-line">
                    <th className="py-2 pr-3 font-medium">Course</th>
                    <th className="py-2 pr-3 font-medium">Instructor</th>
                    <th className="py-2 pr-3 font-medium text-right">Students</th>
                    <th className="py-2 pr-3 font-medium whitespace-nowrap">Join code</th>
                    <th className="py-2 pr-3 font-medium">Status</th>
                    <th className="py-2 pr-3 font-medium">Created</th>
                    <th className="py-2 font-medium"><span className="sr-only">Actions</span></th>
                  </tr>
                </thead>
                <tbody aria-busy={loading}>
                  {!loading && courses.length === 0 && (
                    <tr>
                      <td colSpan={7} className="py-10 text-center text-fg-muted">
                        {filtered ? "No courses match these filters." : "No courses yet. Instructors' courses will appear here."}
                      </td>
                    </tr>
                  )}
                  {courses.map((c) => {
                    const busy = savingId === c.id;
                    const archived = c.status === "archived";
                    const known = teachers?.some((t) => t.id === c.instructor.id);
                    return (
                      <tr key={c.id} className={"border-b border-line last:border-0 " + (busy ? "opacity-60" : "")}>
                        <td className="py-2.5 pr-3">
                          <Link href={`/courses/${c.id}`} className="group flex items-center gap-2.5">
                            <span aria-hidden="true" className="h-8 w-1.5 shrink-0 rounded-full"
                              style={{ background: `hsl(${courseHue(c.id)} 65% 60%)` }} />
                            <span className="min-w-0">
                              <span className="block truncate font-medium text-fg group-hover:text-accent">{c.name}</span>
                              {c.code && <span className="block font-mono text-[11px] text-fg-muted">{c.code}</span>}
                            </span>
                          </Link>
                        </td>
                        <td className="py-2.5 pr-3">
                          <select aria-label={`Instructor for ${c.name}`} value={c.instructor.id}
                            disabled={busy || teachers === null}
                            onChange={(e) => void reassign(c, e.target.value)}
                            className={selectClass + " max-w-[13rem]"}>
                            {!known && (
                              <option value={c.instructor.id}>
                                {c.instructor.full_name || c.instructor.email} (not an active instructor)
                              </option>
                            )}
                            {(teachers ?? []).map((t) => (
                              <option key={t.id} value={t.id}>{t.full_name || t.email}</option>
                            ))}
                          </select>
                        </td>
                        <td className="py-2.5 pr-3 text-right tabular-nums">{c.student_count}</td>
                        <td className="py-2.5 pr-3 whitespace-nowrap">
                          <span className={"font-mono text-xs " + (c.join_enabled && !archived ? "text-fg" : "text-fg-subtle line-through")}
                            title={c.join_enabled && !archived ? "Open for joining" : "Joining closed"}>
                            {c.join_code ? formatJoinCode(c.join_code) : "—"}
                          </span>
                        </td>
                        <td className="py-2.5 pr-3">
                          <span className={"inline-flex items-center gap-1.5 rounded-full border px-2 py-0.5 text-[11px] font-medium " +
                            (archived ? "border-line bg-overlay text-fg-muted" : "border-ok/25 bg-ok/10 text-ok")}>
                            <span className={"h-1.5 w-1.5 rounded-full " + (archived ? "bg-fg-subtle" : "bg-ok")} aria-hidden="true" />
                            {archived ? "Archived" : "Active"}
                          </span>
                        </td>
                        <td className="py-2.5 pr-3 whitespace-nowrap text-fg-muted">{formatDate(c.created_at)}</td>
                        <td className="py-2.5">
                          <div className="flex justify-end gap-1">
                            <button type="button" onClick={() => void archive(c)} disabled={busy}
                              title={archived ? "Restore" : "Archive"} aria-label={`${archived ? "Restore" : "Archive"} ${c.name}`}
                              className="rounded-md p-1.5 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-50">
                              {archived ? <ArchiveRestore size={14} /> : <Archive size={14} />}
                            </button>
                            <button type="button" onClick={() => void remove(c)} disabled={busy}
                              title="Delete" aria-label={`Delete ${c.name}`}
                              className="rounded-md p-1.5 text-fg-muted hover:bg-danger/10 hover:text-danger disabled:opacity-50">
                              <Trash2 size={14} />
                            </button>
                          </div>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}

          {pages > 1 && (
            <div className="flex items-center justify-between pt-1 text-xs text-fg-muted">
              <span>Page {page} of {pages} · {count} courses</span>
              <div className="flex gap-2">
                <Button size="sm" variant="secondary" disabled={page <= 1 || loading}
                  onClick={() => setFilters((f) => ({ ...f, page: page - 1 }))}>
                  Previous
                </Button>
                <Button size="sm" variant="secondary" disabled={page >= pages || loading}
                  onClick={() => setFilters((f) => ({ ...f, page: page + 1 }))}>
                  Next
                </Button>
              </div>
            </div>
          )}
        </CardBody>
      </Card>

      {creating && teachers && (
        <CourseFormDialog teachers={teachers} onClose={() => setCreating(false)}
          onSaved={(course) => {
            setCreating(false);
            setNotice({ kind: "ok", text: `Created ${course.name} for ${course.instructor.full_name || course.instructor.email}.` });
            void load();
          }} />
      )}
    </div>
  );
}

function StatTile({ icon: Icon, label, value, sub }: {
  icon: React.ElementType; label: string; value: number | undefined; sub?: string;
}) {
  return (
    <div className="rounded-xl border border-line bg-panel p-3.5">
      <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
        <Icon size={12} aria-hidden="true" /> {label}
      </div>
      <div className="mt-1.5 text-2xl font-semibold tabular-nums text-fg">
        {value ?? <span className="inline-block h-7 w-10 animate-pulse rounded bg-overlay align-middle" />}
      </div>
      {sub && <div className="mt-0.5 truncate text-[11px] text-fg-muted">{sub}</div>}
    </div>
  );
}
