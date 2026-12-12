"use client";

/**
 * /courses/<id> — one course.
 *
 * Its instructor, co-instructors and administrators manage it here: details,
 * the join code, and the students.  Only the instructor and administrators
 * delete it or choose its co-instructors; a co-instructor can leave it.  Its
 * students see the course and its teachers, and can leave it.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  AlertTriangle, Archive, ArchiveRestore, ArrowLeft, BookOpen, CalendarDays, Check, CheckCircle2, ChevronRight, Clock, Copy, KeyRound,
  GraduationCap, Link2, LogOut, Mail, MoreHorizontal, Pencil, RefreshCw, Search, ShieldCheck, Table2, Trash2, UserMinus,
  UserPlus, UserRound, Users, X, type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { useAuth } from "@/lib/auth-context";
import {
  addCoInstructor, addMember, copyText, courseHue, deleteCourse, formatDate, formatJoinCode, getCourse, joinLink,
  listMembers, newJoinCode, removeCoInstructor, removeMember, updateCourse, type Course, type CourseMember,
  type CoursePerson,
} from "@/lib/courses-api";
import { errorText, fieldErrors } from "@/lib/users-api";
import { CourseBanner } from "./CourseCard";
import { CourseFormDialog } from "./CourseDialogs";
import { Announcements } from "./Announcements";
import { AssignmentsSection } from "./assignments/AssignmentsSection";
import { ExamsSection } from "@/components/exams/ExamsSection";

type Notice = { kind: "ok" | "error"; text: string } | null;

export function CourseDetail() {
  const { courseId } = useParams<{ courseId: string }>();
  const router = useRouter();
  const confirm = useConfirm();
  const { user } = useAuth();

  const [course, setCourse] = useState<Course | null>(null);
  const [missing, setMissing] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [editing, setEditing] = useState(false);
  const [busy, setBusy] = useState(false);
  // Managers see the course in two tabs; "#students" in the address opens the second.
  const [tab, setTab] = useState<"overview" | "students">("overview");

  useEffect(() => {
    if (window.location.hash === "#students") setTab("students");
  }, []);

  function showTab(next: "overview" | "students") {
    setTab(next);
    const { pathname, search } = window.location;
    window.history.replaceState(null, "", next === "students" ? `${pathname}${search}#students` : `${pathname}${search}`);
  }

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setCourse(await getCourse(courseId));
    } catch (err) {
      const code = (err as { error?: { code?: string } })?.error?.code;
      if (code === "not_found") setMissing(true);
      else setLoadError(errorText(err));
    }
  }, [courseId]);

  useEffect(() => { void load(); }, [load]);

  // An administrator looking at someone else's course came from the admin list.
  const viaAdmin = Boolean(course && user?.role === "admin" && course.instructor.id !== user.id);
  const backHref = viaAdmin ? "/admin/courses" : "/courses";
  const backLabel = viaAdmin ? "All courses" : "Courses";

  if (missing) {
    return (
      <div className="mx-auto flex max-w-md flex-col items-center gap-3 py-16 text-center">
        <BookOpen size={22} className="text-fg-subtle" aria-hidden="true" />
        <p className="text-sm font-medium text-fg">Course not found</p>
        <p className="text-xs text-fg-muted">It may have been deleted, or you&apos;re not part of it.</p>
        <Button as="a" size="sm" variant="secondary" href="/courses">Back to courses</Button>
      </div>
    );
  }
  if (loadError) {
    return (
      <div role="alert" className="mx-auto max-w-md py-16 text-center text-sm text-danger">
        {loadError} <button className="underline" onClick={() => void load()}>Retry</button>
      </div>
    );
  }
  if (!course) {
    return (
      <div className="mx-auto max-w-5xl space-y-4" aria-busy="true">
        <div className="h-48 animate-pulse rounded-xl bg-overlay" />
        <div className="h-64 animate-pulse rounded-xl bg-overlay" />
      </div>
    );
  }

  const archived = course.status === "archived";
  const label = course.code || course.name;

  async function patch(changes: Parameters<typeof updateCourse>[1], done: string) {
    if (!course) return;
    setBusy(true);
    setNotice(null);
    try {
      setCourse(await updateCourse(course.id, changes));
      setNotice({ kind: "ok", text: done });
    } catch (err) {
      setNotice({ kind: "error", text: errorText(err) });
    } finally {
      setBusy(false);
    }
  }

  async function archive() {
    if (!course) return;
    const ok = await confirm({
      title: `Archive ${course.name}?`,
      message: "Students keep access to the course, but no one new can join. You can restore it at any time.",
      confirmLabel: "Archive course",
      tone: "warning",
      from: { label, icon: BookOpen },
      to: { label: "Archived", icon: Archive },
      details: [{ label: "Students", value: course.student_count }],
      log: `%COURSE-5-ARCHIVE: ${label} moved to archive`,
    });
    if (ok) await patch({ status: "archived" }, "Course archived. It no longer accepts new students.");
  }

  async function remove() {
    if (!course) return;
    const ok = await confirm({
      title: `Delete ${course.name}?`,
      message: "The course and its student list are deleted for good. Students' own labs are not affected.",
      confirmLabel: "Delete course",
      tone: "danger",
      from: { label, icon: BookOpen },
      to: { label: "Deleted", icon: Trash2 },
      details: [{ label: "Students enrolled", value: course.student_count }],
      log: `%COURSE-3-DELETE: ${label} and ${course.student_count} enrolment(s) will be removed`,
    });
    if (!ok) return;
    setBusy(true);
    try {
      await deleteCourse(course.id);
      router.push(backHref);
    } catch (err) {
      setNotice({ kind: "error", text: errorText(err) });
      setBusy(false);
    }
  }

  async function leave() {
    if (!course || !user) return;
    const ok = await confirm({
      title: `Leave ${course.name}?`,
      message: "You'll stop seeing this course. To come back you'll need its join code again.",
      confirmLabel: "Leave course",
      tone: "warning",
      from: { label: user.full_name || "You", icon: UserRound },
      to: { label, icon: LogOut },
      log: `%COURSE-5-LEAVE: ${user.email} leaving ${label}`,
    });
    if (!ok) return;
    setBusy(true);
    try {
      await removeMember(course.id, user.id);
      router.push("/courses");
    } catch (err) {
      setNotice({ kind: "error", text: errorText(err) });
      setBusy(false);
    }
  }

  /** Leave a course you co-teach. */
  async function stopTeaching() {
    if (!course || !user) return;
    const ok = await confirm({
      title: `Leave ${course.name}?`,
      message: "You stop teaching this course and no longer see it. Its instructor can add you again.",
      confirmLabel: "Leave course",
      tone: "warning",
      from: { label: user.full_name || "You", icon: GraduationCap },
      to: { label, icon: LogOut },
      log: `%COURSE-5-TEACHER_LEAVE: ${user.email} leaving ${label}`,
    });
    if (!ok) return;
    setBusy(true);
    try {
      await removeCoInstructor(course.id, user.id);
      router.push("/courses");
    } catch (err) {
      setNotice({ kind: "error", text: errorText(err) });
      setBusy(false);
    }
  }

  const joinOpen = course.join_enabled && !archived;
  const hue = courseHue(course.id);
  const coTeaching = Boolean(user && course.co_instructors.some((p) => p.id === user.id));

  return (
    <div className="mx-auto max-w-6xl space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <nav aria-label="Breadcrumb" className="flex min-w-0 items-center gap-1.5 text-xs text-fg-muted">
          <Link href={backHref} className="inline-flex items-center gap-1 hover:text-fg">
            <ArrowLeft size={13} aria-hidden="true" /> {backLabel}
          </Link>
          <ChevronRight size={12} className="text-fg-subtle" aria-hidden="true" />
          <span className="truncate font-medium text-fg" aria-current="page">{label}</span>
        </nav>
        {viaAdmin && (
          <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-panel px-2.5 py-1 text-[11px] text-fg-muted">
            <ShieldCheck size={12} className="text-accent" aria-hidden="true" /> Managing as an administrator
          </span>
        )}
      </div>

      {/* Header */}
      <section className="overflow-hidden rounded-xl border border-line bg-panel">
        <CourseBanner course={course} className="h-28 sm:h-36" />
        <div className="flex flex-col gap-4 px-5 pb-5 sm:flex-row sm:items-end sm:justify-between">
          <div className="min-w-0 flex-1 space-y-2">
            <span aria-hidden="true"
              className="-mt-9 flex size-[4.5rem] items-center justify-center rounded-2xl border-4 border-panel text-lg font-bold uppercase shadow-sm"
              style={{ background: `hsl(${hue} 45% 93%)`, color: `hsl(${hue} 60% 35%)` }}>
              {(course.code || course.name).replace(/[^A-Za-z0-9]/g, "").slice(0, 4)}
            </span>
            <div className="flex flex-wrap items-center gap-1.5">
              {course.code && (
                <span className="rounded-md bg-accent-subtle px-2 py-0.5 font-mono text-xs font-semibold text-accent">
                  {course.code}
                </span>
              )}
              {archived ? (
                <span className="inline-flex items-center gap-1 rounded-md bg-overlay px-2 py-0.5 text-xs font-medium text-fg-muted">
                  <Archive size={11} aria-hidden="true" /> Archived
                </span>
              ) : course.can_manage && (
                <span className={"inline-flex items-center gap-1.5 rounded-md px-2 py-0.5 text-xs font-medium " +
                  (joinOpen ? "bg-ok/10 text-ok" : "bg-warn/10 text-warn")}>
                  <span className={"size-1.5 rounded-full " + (joinOpen ? "bg-ok" : "bg-warn")} aria-hidden="true" />
                  {joinOpen ? "Open for joining" : "Joining closed"}
                </span>
              )}
            </div>
            <h1 className="text-2xl font-semibold tracking-tight text-fg sm:text-3xl">{course.name}</h1>
            {course.description && (
              <p className="max-w-3xl whitespace-pre-line text-sm leading-relaxed text-fg-muted">{course.description}</p>
            )}
          </div>

          <div className="flex shrink-0 flex-wrap items-center gap-2">
            {course.can_manage ? (
              <>
                <Button as="a" size="sm" href={`/courses/${course.id}/gradebook`} data-ripple
                  onClick={(e) => { e.preventDefault(); router.push(`/courses/${course.id}/gradebook`); }}>
                  <Table2 size={13} aria-hidden="true" /> Gradebook
                </Button>
                <Button size="sm" variant="secondary" data-ripple disabled={busy} onClick={() => setEditing(true)}>
                  <Pencil size={13} aria-hidden="true" /> Edit
                </Button>
                <MoreMenu label={`More actions for ${label}`} disabled={busy} items={[
                  archived
                    ? { label: "Restore course", icon: ArchiveRestore,
                        run: () => void patch({ status: "active" }, "Course restored.") }
                    : { label: "Archive course", icon: Archive, run: () => void archive() },
                  ...(course.can_administer
                    ? [{ label: "Delete course", icon: Trash2, run: () => void remove(), danger: true }]
                    : coTeaching ? [{ label: "Leave course", icon: LogOut, run: () => void stopTeaching() }] : []),
                ]} />
              </>
            ) : (
              <Button size="sm" variant="secondary" data-ripple disabled={busy} onClick={() => void leave()}>
                <LogOut size={13} aria-hidden="true" /> Leave course
              </Button>
            )}
          </div>
        </div>

        <dl className="grid grid-cols-2 border-t border-line sm:grid-cols-4">
          <Fact label="Instructor" icon={UserRound} className="col-span-2 sm:col-span-1">
            <span className="flex min-w-0 items-center gap-2">
              <span aria-hidden="true"
                className="flex size-6 shrink-0 items-center justify-center rounded-full bg-accent-subtle text-[10px] font-semibold text-accent">
                {initials(course.instructor.full_name, course.instructor.email)}
              </span>
              <span className="truncate">{course.instructor.full_name || course.instructor.email}</span>
              {course.co_instructors.length > 0 && (
                <span className="shrink-0 rounded-full bg-overlay px-1.5 py-px text-[11px] font-medium text-fg-muted"
                  title={`Co-instructors: ${course.co_instructors.map((p) => p.full_name || p.email).join(", ")}`}>
                  +{course.co_instructors.length}
                  <span className="sr-only"> co-instructor{course.co_instructors.length === 1 ? "" : "s"}</span>
                </span>
              )}
              {!course.can_manage && (
                <a href={`mailto:${course.instructor.email}`} aria-label={`Email ${course.instructor.full_name || "the instructor"}`}
                  className="inline-flex shrink-0 items-center gap-1 rounded p-1 text-accent hover:bg-accent-subtle">
                  <Mail size={13} aria-hidden="true" />
                </a>
              )}
            </span>
          </Fact>
          <Fact label="Students" icon={Users}>
            <span className="tabular-nums">{course.student_count}</span>
          </Fact>
          <Fact label={course.joined_at ? "You joined" : "Created"} icon={CalendarDays}>
            {formatDate(course.joined_at ?? course.created_at)}
          </Fact>
          <Fact label="Last updated" icon={Clock}>{formatDate(course.updated_at)}</Fact>
        </dl>
      </section>

      {notice && (
        <div role={notice.kind === "error" ? "alert" : "status"}
          className={"flex items-start gap-2.5 rounded-lg border px-3.5 py-2.5 text-sm " +
            (notice.kind === "error" ? "border-danger/30 bg-danger/5 text-danger" : "border-ok/30 bg-ok/5 text-ok")}>
          {notice.kind === "error"
            ? <AlertTriangle size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
            : <CheckCircle2 size={15} className="mt-0.5 shrink-0" aria-hidden="true" />}
          <span className="flex-1">{notice.text}</span>
          <button onClick={() => setNotice(null)} aria-label="Dismiss" className="rounded p-0.5 hover:bg-overlay">
            <X size={13} />
          </button>
        </div>
      )}

      {course.can_manage ? (
        <>
          <div role="tablist" aria-label="Course sections" className="flex gap-1 border-b border-line"
            onKeyDown={(e) => {
              if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
              const next = tab === "overview" ? "students" : "overview";
              showTab(next);
              document.getElementById(`course-tab-${next}`)?.focus();
            }}>
            {([["overview", "Overview", undefined], ["students", "Students", course.student_count]] as const).map(([id, text, n]) => {
              const on = tab === id;
              return (
                <button key={id} id={`course-tab-${id}`} role="tab" type="button" aria-selected={on}
                  aria-controls={`course-panel-${id}`} tabIndex={on ? 0 : -1} data-ripple onClick={() => showTab(id)}
                  className={"relative flex items-center gap-1.5 px-3 py-2.5 text-sm transition-colors " +
                    (on ? "font-semibold text-fg" : "text-fg-muted hover:text-fg")}>
                  {text}
                  {n !== undefined && (
                    <span className={"rounded-full px-1.5 py-px text-[11px] font-medium tabular-nums " +
                      (on ? "bg-accent-subtle text-accent" : "bg-overlay text-fg-muted")}>{n}</span>
                  )}
                  {on && <span className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-accent" aria-hidden="true" />}
                </button>
              );
            })}
          </div>

          <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_19rem]">
            <div id={`course-panel-${tab}`} role="tabpanel" aria-labelledby={`course-tab-${tab}`} className="min-w-0 space-y-5">
              {tab === "overview" ? (
                <>
                  <Announcements course={course} />
                  <AssignmentsSection course={course} />
                  <ExamsSection course={course} />
                </>
              ) : (
                <Roster course={course} onCountChange={(n) => setCourse((c) => (c ? { ...c, student_count: n } : c))} />
              )}
            </div>
            <div className="space-y-5 lg:sticky lg:top-4">
              <JoinCodePanel course={course} busy={busy}
                onChange={(c) => setCourse(c)}
                onToggle={(on) => void patch({ join_enabled: on },
                  on ? "Students can join with the code again." : "Joining is closed. The code no longer works.")} />
              <TeachersPanel course={course} onChange={(c) => setCourse(c)} />
            </div>
          </div>
        </>
      ) : (
        <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_19rem]">
          <div className="min-w-0 space-y-5">
            <Announcements course={course} />
            <AssignmentsSection course={course} />
            <ExamsSection course={course} />
          </div>
          <InstructorCard course={course} />
        </div>
      )}

      {editing && (
        <CourseFormDialog course={course} onClose={() => setEditing(false)}
          onSaved={(c) => { setCourse(c); setEditing(false); setNotice({ kind: "ok", text: "Course updated." }); }} />
      )}
    </div>
  );
}

/** A student's way to reach the instructor (and co-instructors), beside the course content. */
function InstructorCard({ course }: { course: Course }) {
  const name = course.instructor.full_name || course.instructor.email;
  const hue = courseHue(course.id);
  const co = course.co_instructors;
  return (
    <aside aria-labelledby="instructor-title" className="rounded-xl border border-line bg-panel p-4 lg:sticky lg:top-4">
      <h2 id="instructor-title" className="text-[11px] font-semibold uppercase tracking-wide text-fg-subtle">
        {co.length ? "Your instructors" : "Your instructor"}
      </h2>
      <div className="mt-3 flex items-center gap-3">
        <span aria-hidden="true"
          className="flex size-11 shrink-0 items-center justify-center rounded-full text-sm font-semibold"
          style={{ background: `hsl(${hue} 45% 93%)`, color: `hsl(${hue} 60% 35%)` }}>
          {initials(course.instructor.full_name, course.instructor.email)}
        </span>
        <div className="min-w-0">
          <p className="truncate text-sm font-semibold text-fg">{name}</p>
          <p className="truncate text-xs text-fg-muted">{course.instructor.email}</p>
        </div>
      </div>
      <Button as="a" size="sm" variant="secondary" href={`mailto:${course.instructor.email}`} data-ripple className="mt-4 w-full">
        <Mail size={13} aria-hidden="true" /> Send an email
      </Button>
      {co.length > 0 && (
        <ul className="mt-4 space-y-2 border-t border-line pt-3" aria-label="Co-instructors">
          {co.map((p) => (
            <li key={p.id} className="flex items-center gap-2.5">
              <span aria-hidden="true"
                className="flex size-7 shrink-0 items-center justify-center rounded-full bg-accent-subtle text-[10px] font-semibold text-accent">
                {initials(p.full_name, p.email)}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-xs font-medium text-fg">{p.full_name || p.email}</span>
                <span className="block text-[11px] text-fg-subtle">Co-instructor</span>
              </span>
              <a href={`mailto:${p.email}`} aria-label={`Email ${p.full_name || p.email}`} data-ripple
                className="inline-flex shrink-0 items-center rounded p-1.5 text-accent hover:bg-accent-subtle">
                <Mail size={13} aria-hidden="true" />
              </a>
            </li>
          ))}
        </ul>
      )}
    </aside>
  );
}

/** One fact in the strip under the course header. */
function Fact({ label, icon: Icon, className = "", children }: {
  label: string; icon?: LucideIcon; className?: string; children: React.ReactNode;
}) {
  return (
    <div className={"min-w-0 border-line px-5 py-3 [&:not(:first-child)]:border-t sm:[&:not(:first-child)]:border-l sm:[&:not(:first-child)]:border-t-0 " + className}>
      <dt className="flex items-center gap-1.5 text-[11px] font-medium uppercase tracking-wide text-fg-subtle">
        {Icon && <Icon size={12} aria-hidden="true" />}{label}
      </dt>
      <dd className="mt-1 text-sm font-medium text-fg">{children}</dd>
    </div>
  );
}

/** "⋯" button with a short menu of less common actions. */
function MoreMenu({ label, disabled, items }: {
  label: string;
  disabled?: boolean;
  items: { label: string; icon: LucideIcon; run: () => void; danger?: boolean }[];
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) setOpen(false); };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [open]);

  return (
    <div ref={ref} className="relative">
      <Button size="sm" variant="secondary" data-ripple disabled={disabled} onClick={() => setOpen((o) => !o)}
        aria-label={label} aria-haspopup="menu" aria-expanded={open} title="More actions">
        <MoreHorizontal size={14} aria-hidden="true" />
      </Button>
      {open && (
        <div role="menu" className="auth-alert absolute right-0 top-full z-20 mt-1 w-44 rounded-md border border-line bg-panel py-1 shadow-lg">
          {items.map(({ label: text, icon: Icon, run, danger }) => (
            <button key={text} role="menuitem" type="button" onClick={() => { setOpen(false); run(); }}
              className={"flex w-full items-center gap-2 px-3 py-2 text-left text-xs hover:bg-overlay " +
                (danger ? "text-danger" : "text-fg")}>
              <Icon size={13} aria-hidden="true" /> {text}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

// ── Join code ────────────────────────────────────────────────────────────────

function JoinCodePanel({ course, busy, onChange, onToggle }: {
  course: Course;
  busy: boolean;
  onChange: (course: Course) => void;
  onToggle: (on: boolean) => void;
}) {
  const confirm = useConfirm();
  const [copied, setCopied] = useState<"code" | "link" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [rotating, setRotating] = useState(false);
  const code = course.join_code ?? "";
  const archived = course.status === "archived";
  const open = course.join_enabled && !archived;

  async function copy(what: "code" | "link") {
    try {
      await copyText(what === "code" ? formatJoinCode(code) : joinLink(code));
      setError(null);
      setCopied(what);
      setTimeout(() => setCopied(null), 1600);
    } catch {
      setError("Couldn't copy. Select the code and copy it yourself.");
    }
  }

  async function rotate() {
    const ok = await confirm({
      title: "Issue a new join code?",
      message: "The current code and invite link stop working straight away. Students already in the course aren't affected.",
      confirmLabel: "New code",
      tone: "warning",
      from: { label: formatJoinCode(code), icon: KeyRound },
      to: { label: "New code", icon: RefreshCw },
      log: `%COURSE-4-KEY_ROTATE: join code ${formatJoinCode(code)} revoked`,
    });
    if (!ok) return;
    setRotating(true);
    setError(null);
    try {
      const { join_code } = await newJoinCode(course.id);
      onChange({ ...course, join_code });
    } catch (err) {
      setError(errorText(err));
    } finally {
      setRotating(false);
    }
  }

  return (
    <section className="space-y-3 rounded-xl border border-line bg-panel p-4" aria-labelledby="join-code-title">
      <div className="flex items-center gap-2">
        <KeyRound size={14} className="text-accent" aria-hidden="true" />
        <h2 id="join-code-title" className="flex-1 text-sm font-semibold text-fg">Join code</h2>
        <span className={"inline-flex items-center gap-1.5 text-[11px] font-medium " + (open ? "text-ok" : "text-fg-muted")}>
          <span className={"h-1.5 w-1.5 rounded-full " + (open ? "bg-ok" : "bg-fg-subtle")} aria-hidden="true" />
          {open ? "Open" : "Closed"}
        </span>
      </div>

      <div className={"select-all rounded-lg border border-dashed px-3 py-3 text-center font-mono text-2xl font-semibold tracking-[0.25em] " +
        (open ? "border-accent/40 bg-accent-subtle text-accent" : "border-line bg-overlay text-fg-subtle line-through decoration-1")}
        aria-label={`Join code ${code.split("").join(" ")}`}>
        {formatJoinCode(code)}
      </div>

      <div className="grid grid-cols-2 gap-2">
        <button type="button" onClick={() => void copy("code")}
          className="inline-flex items-center justify-center gap-1.5 rounded-md border border-line px-2 py-1.5 text-xs text-fg hover:bg-overlay">
          {copied === "code" ? <Check size={12} className="text-ok" /> : <Copy size={12} />}
          {copied === "code" ? "Copied" : "Copy code"}
        </button>
        <button type="button" onClick={() => void copy("link")}
          className="inline-flex items-center justify-center gap-1.5 rounded-md border border-line px-2 py-1.5 text-xs text-fg hover:bg-overlay">
          {copied === "link" ? <Check size={12} className="text-ok" /> : <Link2 size={12} />}
          {copied === "link" ? "Copied" : "Copy invite link"}
        </button>
      </div>

      {archived ? (
        <p className="text-[11px] text-fg-muted">Archived courses don&apos;t accept new students. Restore it to reopen joining.</p>
      ) : (
        <label className="flex cursor-pointer items-center justify-between gap-3 rounded-md bg-overlay px-3 py-2">
          <span>
            <span className="block text-xs font-medium text-fg">Accept new students</span>
            <span className="block text-[11px] text-fg-muted">Turn off to stop anyone joining with the code.</span>
          </span>
          <button type="button" role="switch" aria-checked={course.join_enabled} disabled={busy}
            onClick={() => onToggle(!course.join_enabled)}
            className={"relative h-5 w-9 shrink-0 rounded-full transition-colors disabled:opacity-60 " +
              (course.join_enabled ? "bg-accent" : "bg-line")}>
            <span className={"absolute top-0.5 h-4 w-4 rounded-full bg-white shadow transition-[left] " +
              (course.join_enabled ? "left-[18px]" : "left-0.5")} />
            <span className="sr-only">Accept new students</span>
          </button>
        </label>
      )}

      <button type="button" onClick={() => void rotate()} disabled={rotating}
        className="inline-flex items-center gap-1.5 text-[11px] text-fg-muted hover:text-fg disabled:opacity-60">
        <RefreshCw size={11} className={rotating ? "animate-spin" : ""} aria-hidden="true" />
        Issue a new code
      </button>
      {error && <p role="alert" className="text-[11px] text-danger">{error}</p>}
    </section>
  );
}

// ── Teachers ─────────────────────────────────────────────────────────────────

/**
 * The course's instructor and co-instructors, beside the join code.  The
 * instructor and administrators add co-instructors by email and remove them.
 */
function TeachersPanel({ course, onChange }: { course: Course; onChange: (course: Course) => void }) {
  const confirm = useConfirm();
  const [email, setEmail] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);
  const label = course.code || course.name;

  async function add(e: React.FormEvent) {
    e.preventDefault();
    if (!email.trim() || adding) return;
    setAdding(true);
    setError(null);
    setNotice(null);
    try {
      const added = await addCoInstructor(course.id, email.trim());
      const person: CoursePerson = { id: added.id, full_name: added.full_name, email: added.email, role: added.role };
      onChange({ ...course, co_instructors: [...course.co_instructors, person] });
      setEmail("");
      setNotice(`${added.full_name || added.email} now co-teaches this course.`);
    } catch (err) {
      setError(fieldErrors(err).email ?? errorText(err));
    } finally {
      setAdding(false);
    }
  }

  async function remove(person: CoursePerson) {
    const name = person.full_name || person.email;
    const ok = await confirm({
      title: `Remove ${name}?`,
      message: "They stop teaching this course and no longer see it. Assignments, grades and exams they set stay.",
      confirmLabel: "Remove co-instructor",
      tone: "danger",
      from: { label: name, icon: GraduationCap },
      to: { label, icon: UserMinus },
      log: `%COURSE-5-TEACHER_DOWN: ${person.email} removed from ${label}`,
    });
    if (!ok) return;
    setRemoving(person.id);
    setError(null);
    setNotice(null);
    try {
      await removeCoInstructor(course.id, person.id);
      onChange({ ...course, co_instructors: course.co_instructors.filter((p) => p.id !== person.id) });
      setNotice(`Removed ${name}.`);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setRemoving(null);
    }
  }

  const rows: { person: CoursePerson; lead: boolean }[] = [
    { person: course.instructor, lead: true },
    ...course.co_instructors.map((person) => ({ person, lead: false })),
  ];

  return (
    <section className="space-y-3 rounded-xl border border-line bg-panel p-4" aria-labelledby="teachers-title">
      <div className="flex items-center gap-2">
        <GraduationCap size={14} className="text-accent" aria-hidden="true" />
        <h2 id="teachers-title" className="flex-1 text-sm font-semibold text-fg">Teachers</h2>
        <span className="text-[11px] tabular-nums text-fg-muted">{rows.length}</span>
      </div>

      <ul className="space-y-2">
        {rows.map(({ person, lead }) => (
          <li key={person.id} className="flex items-center gap-2.5">
            <span aria-hidden="true"
              className="flex size-7 shrink-0 items-center justify-center rounded-full bg-accent-subtle text-[10px] font-semibold text-accent">
              {initials(person.full_name, person.email)}
            </span>
            <span className="min-w-0 flex-1">
              <span className="block truncate text-xs font-medium text-fg">{person.full_name || person.email}</span>
              <span className="block text-[11px] text-fg-subtle">{lead ? "Instructor" : "Co-instructor"}</span>
            </span>
            {!lead && course.can_administer && (
              <button type="button" onClick={() => void remove(person)} disabled={removing === person.id} data-ripple
                aria-label={`Remove ${person.full_name || person.email}`} title="Remove co-instructor"
                className="shrink-0 rounded-md p-1.5 text-fg-muted hover:bg-danger/10 hover:text-danger disabled:opacity-50">
                <UserMinus size={13} />
              </button>
            )}
          </li>
        ))}
      </ul>

      {course.can_administer && (
        <form onSubmit={add} className="space-y-1.5" noValidate>
          <div className="flex gap-2">
            <label className="relative min-w-0 flex-1">
              <span className="sr-only">Instructor email</span>
              <UserPlus size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
              <input type="email" value={email} onChange={(e) => setEmail(e.target.value)}
                placeholder="Add a co-instructor by email" aria-invalid={error ? true : undefined}
                className="w-full rounded-md border border-line bg-panel py-1.5 pl-8 pr-2 text-xs text-fg outline-none focus:border-accent aria-[invalid=true]:border-danger" />
            </label>
            <Button type="submit" size="sm" data-ripple disabled={!email.trim() || adding} loading={adding}>Add</Button>
          </div>
          <p className="text-[11px] text-fg-muted">
            Co-instructors manage students, assignments, grades and exams. Only the instructor and administrators delete the course or choose co-instructors.
          </p>
          {error && <p role="alert" className="text-[11px] text-danger">{error}</p>}
          {notice && !error && <p role="status" className="text-[11px] text-ok">{notice}</p>}
        </form>
      )}
    </section>
  );
}

// ── Students ─────────────────────────────────────────────────────────────────

function initials(name: string, email: string): string {
  const parts = (name || email).split(/[\s@.]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || "?";
}

function Roster({ course, onCountChange }: { course: Course; onCountChange: (n: number) => void }) {
  const confirm = useConfirm();
  const [members, setMembers] = useState<CourseMember[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [email, setEmail] = useState("");
  const [addError, setAddError] = useState<string | null>(null);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const archived = course.status === "archived";

  const load = useCallback(async () => {
    setLoadError(null);
    try {
      setMembers(await listMembers(course.id));
    } catch (err) {
      setLoadError(errorText(err));
    }
  }, [course.id]);

  useEffect(() => { void load(); }, [load]);

  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!members || !q) return members ?? [];
    return members.filter((m) => m.full_name.toLowerCase().includes(q) || m.email.toLowerCase().includes(q));
  }, [members, query]);

  async function add(e: React.FormEvent) {
    e.preventDefault();
    if (!email.trim() || adding) return;
    setAdding(true);
    setAddError(null);
    setNotice(null);
    try {
      const member = await addMember(course.id, email.trim());
      const next = [...(members ?? []), member].sort((a, b) =>
        (a.full_name || a.email).localeCompare(b.full_name || b.email));
      setMembers(next);
      onCountChange(next.length);
      setEmail("");
      setNotice(`Added ${member.full_name || member.email}.`);
    } catch (err) {
      setAddError(fieldErrors(err).email ?? errorText(err));
    } finally {
      setAdding(false);
    }
  }

  async function kick(member: CourseMember) {
    const name = member.full_name || member.email;
    const ok = await confirm({
      title: `Remove ${name}?`,
      message: course.join_enabled && !archived
        ? "They lose access to this course. They could rejoin with the join code while joining is open."
        : "They lose access to this course.",
      confirmLabel: "Remove student",
      tone: "danger",
      from: { label: name, icon: UserRound },
      to: { label: course.code || "Course", icon: UserMinus },
      log: `%COURSE-5-MEMBER_DOWN: ${member.email} removed from ${course.code || course.name}`,
    });
    if (!ok) return;
    setRemoving(member.id);
    setNotice(null);
    try {
      await removeMember(course.id, member.id);
      const next = (members ?? []).filter((m) => m.id !== member.id);
      setMembers(next);
      onCountChange(next.length);
      setNotice(`Removed ${name}.`);
    } catch (err) {
      setAddError(errorText(err));
    } finally {
      setRemoving(null);
    }
  }

  return (
    <section className="overflow-hidden rounded-xl border border-line bg-panel" aria-labelledby="roster-title">
      <div className="flex flex-wrap items-center gap-3 border-b border-line px-4 py-3">
        <Users size={14} className="text-accent" aria-hidden="true" />
        <h2 id="roster-title" className="flex-1 text-sm font-semibold text-fg">
          Students{members ? <span className="ml-1.5 font-normal text-fg-muted">{members.length}</span> : null}
        </h2>
        {members && members.length > 0 && (
          <label className="relative w-full sm:w-56">
            <span className="sr-only">Search students</span>
            <Search size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search students"
              className="w-full rounded-md border border-line bg-panel py-1.5 pl-8 pr-2 text-xs text-fg outline-none focus:border-accent" />
          </label>
        )}
      </div>

      {!archived && (
        <form onSubmit={add} className="space-y-1.5 border-b border-line bg-overlay/40 px-4 py-3" noValidate>
          <div className="flex gap-2">
            <label className="relative flex-1">
              <span className="sr-only">Student email</span>
              <UserPlus size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
              <input type="email" value={email} onChange={(e) => setEmail(e.target.value)}
                placeholder="Add a student by email" aria-invalid={addError ? true : undefined}
                className="w-full rounded-md border border-line bg-panel py-1.5 pl-8 pr-2 text-[13px] text-fg outline-none focus:border-accent aria-[invalid=true]:border-danger" />
            </label>
            <Button type="submit" size="sm" data-ripple disabled={!email.trim() || adding} loading={adding}>Add</Button>
          </div>
          {addError && <p role="alert" className="text-[11px] text-danger">{addError}</p>}
          {notice && !addError && <p role="status" className="text-[11px] text-ok">{notice}</p>}
        </form>
      )}

      {loadError ? (
        <p role="alert" className="px-4 py-8 text-center text-sm text-danger">
          {loadError} <button className="underline" onClick={() => void load()}>Retry</button>
        </p>
      ) : members === null ? (
        <div className="space-y-3 px-4 py-4" aria-busy="true">
          {[0, 1, 2].map((i) => (
            <div key={i} className="flex items-center gap-3">
              <span className="size-8 animate-pulse rounded-full bg-overlay" />
              <span className="h-3 w-1/3 animate-pulse rounded bg-overlay" />
            </div>
          ))}
        </div>
      ) : members.length === 0 ? (
        <div className="flex flex-col items-center gap-2 px-4 py-12 text-center">
          <span className="flex size-10 items-center justify-center rounded-full bg-overlay text-fg-subtle" aria-hidden="true">
            <Users size={18} />
          </span>
          <p className="text-sm font-medium text-fg">No students yet</p>
          <p className="text-xs text-fg-muted">
            {archived ? "This course is archived." : "Share the join code, or add students by email above."}
          </p>
        </div>
      ) : (
        <>
          <div className="hidden grid-cols-[minmax(0,1fr)_9rem_10rem_2.5rem] gap-3 border-b border-line bg-overlay/60 px-4 py-2 text-[11px] font-semibold uppercase tracking-wide text-fg-muted sm:grid">
            <span>Student</span>
            <span>Joined</span>
            <span>How</span>
            <span className="sr-only">Remove</span>
          </div>
          <ul className="divide-y divide-line">
            {shown.map((m) => (
              <li key={m.id}
                className="grid grid-cols-[minmax(0,1fr)_2.5rem] items-center gap-3 px-4 py-2.5 transition-colors hover:bg-overlay/50 sm:grid-cols-[minmax(0,1fr)_9rem_10rem_2.5rem]">
                <div className="flex min-w-0 items-center gap-3">
                  <span aria-hidden="true"
                    className="flex size-8 shrink-0 items-center justify-center rounded-full bg-accent-subtle text-[11px] font-semibold text-accent">
                    {initials(m.full_name, m.email)}
                  </span>
                  <div className="min-w-0">
                    <div className="flex items-center gap-1.5">
                      <span className="truncate text-sm font-medium text-fg">{m.full_name || m.email}</span>
                      {m.status !== "active" && (
                        <span className="shrink-0 rounded bg-warn/10 px-1.5 text-[10px] font-medium capitalize text-warn">{m.status}</span>
                      )}
                    </div>
                    {m.full_name && <div className="truncate text-xs text-fg-muted">{m.email}</div>}
                    <div className="text-[11px] text-fg-subtle sm:hidden">
                      Joined {formatDate(m.joined_at)} · {m.added_by ? `added by ${m.added_by}` : "with the code"}
                    </div>
                  </div>
                </div>
                <span className="hidden text-xs text-fg-muted sm:block">{formatDate(m.joined_at)}</span>
                <span className="hidden truncate text-xs text-fg-muted sm:block" title={m.added_by ? `Added by ${m.added_by}` : undefined}>
                  {m.added_by ? `Added by ${m.added_by}` : "Join code"}
                </span>
                <button type="button" onClick={() => void kick(m)} disabled={removing === m.id}
                  aria-label={`Remove ${m.full_name || m.email}`} title="Remove from course"
                  className="justify-self-end rounded-md p-1.5 text-fg-muted hover:bg-danger/10 hover:text-danger disabled:opacity-50">
                  <UserMinus size={14} />
                </button>
              </li>
            ))}
            {shown.length === 0 && (
              <li className="px-4 py-8 text-center text-xs text-fg-muted">No students match “{query}”.</li>
            )}
          </ul>
        </>
      )}
    </section>
  );
}
