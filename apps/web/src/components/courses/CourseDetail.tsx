"use client";

/**
 * /courses/<id> — one course.
 *
 * Its instructor and administrators manage it here: details, the join code,
 * and the students.  Its students see the course and can leave it.
 */

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  Archive, ArchiveRestore, ArrowLeft, BookOpen, Check, ClipboardList, Copy, KeyRound,
  Link2, LogOut, Mail, Pencil, RefreshCw, Search, ShieldCheck, Trash2, UserMinus,
  UserPlus, UserRound, Users,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { useAuth } from "@/lib/auth-context";
import {
  addMember, copyText, deleteCourse, formatDate, formatJoinCode, getCourse, joinLink, listMembers,
  newJoinCode, removeMember, updateCourse, type Course, type CourseMember,
} from "@/lib/courses-api";
import { errorText, fieldErrors } from "@/lib/users-api";
import { CourseBanner } from "./CourseCard";
import { CourseFormDialog } from "./CourseDialogs";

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

  return (
    <div className="mx-auto max-w-5xl space-y-4">
      <Link href={backHref} className="inline-flex items-center gap-1 text-xs text-fg-muted hover:text-fg">
        <ArrowLeft size={13} aria-hidden="true" /> {backLabel}
      </Link>

      {/* Header */}
      <section className="overflow-hidden rounded-xl border border-line bg-panel">
        <CourseBanner course={course} className="h-20" />
        <div className="flex flex-wrap items-start justify-between gap-4 p-5">
          <div className="min-w-0 flex-1 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
              {course.code && <span className="font-mono text-accent">{course.code}</span>}
              {archived && (
                <span className="inline-flex items-center gap-1 rounded bg-overlay px-1.5 py-0.5 normal-case">
                  <Archive size={10} aria-hidden="true" /> Archived
                </span>
              )}
            </div>
            <h1 className="text-xl font-semibold text-fg">{course.name}</h1>
            {course.description && (
              <p className="max-w-2xl whitespace-pre-line text-sm text-fg-muted">{course.description}</p>
            )}
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1 pt-1 text-xs text-fg-muted">
              <span className="inline-flex items-center gap-1.5">
                <UserRound size={12} aria-hidden="true" />
                {course.instructor.full_name || course.instructor.email}
                {!course.can_manage && (
                  <a href={`mailto:${course.instructor.email}`} className="inline-flex items-center gap-1 text-accent hover:underline">
                    <Mail size={11} aria-hidden="true" /> Email
                  </a>
                )}
              </span>
              <span className="inline-flex items-center gap-1.5">
                <Users size={12} aria-hidden="true" />
                {course.student_count} {course.student_count === 1 ? "student" : "students"}
              </span>
              <span>
                {course.joined_at ? `Joined ${formatDate(course.joined_at)}` : `Created ${formatDate(course.created_at)}`}
              </span>
            </div>
            {viaAdmin && (
              <p className="inline-flex items-center gap-1.5 pt-1 text-[11px] text-fg-subtle">
                <ShieldCheck size={12} aria-hidden="true" /> You&apos;re managing this course as an administrator.
              </p>
            )}
          </div>

          <div className="flex flex-wrap gap-2">
            {course.can_manage ? (
              <>
                <Button size="sm" variant="secondary" disabled={busy} onClick={() => setEditing(true)}>
                  <Pencil size={13} aria-hidden="true" /> Edit
                </Button>
                {archived ? (
                  <Button size="sm" variant="secondary" disabled={busy}
                    onClick={() => void patch({ status: "active" }, "Course restored.")}>
                    <ArchiveRestore size={13} aria-hidden="true" /> Restore
                  </Button>
                ) : (
                  <Button size="sm" variant="secondary" disabled={busy} onClick={() => void archive()}>
                    <Archive size={13} aria-hidden="true" /> Archive
                  </Button>
                )}
                <Button size="sm" variant="danger" disabled={busy} onClick={() => void remove()}>
                  <Trash2 size={13} aria-hidden="true" /> Delete
                </Button>
              </>
            ) : (
              <Button size="sm" variant="secondary" disabled={busy} onClick={() => void leave()}>
                <LogOut size={13} aria-hidden="true" /> Leave course
              </Button>
            )}
          </div>
        </div>
      </section>

      {notice && (
        <div role={notice.kind === "error" ? "alert" : "status"}
          className={"rounded-md border px-3 py-2 text-sm " +
            (notice.kind === "error" ? "border-danger bg-danger/5 text-danger" : "border-ok bg-ok/5 text-ok")}>
          {notice.text}
        </div>
      )}

      {course.can_manage ? (
        <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-[1fr_19rem]">
          <Roster course={course} onCountChange={(n) => setCourse((c) => (c ? { ...c, student_count: n } : c))} />
          <div className="space-y-4">
            <JoinCodePanel course={course} busy={busy}
              onChange={(c) => setCourse(c)}
              onToggle={(on) => void patch({ join_enabled: on },
                on ? "Students can join with the code again." : "Joining is closed. The code no longer works.")} />
            <AssignmentsPlaceholder manager />
          </div>
        </div>
      ) : (
        <AssignmentsPlaceholder />
      )}

      {editing && (
        <CourseFormDialog course={course} onClose={() => setEditing(false)}
          onSaved={(c) => { setCourse(c); setEditing(false); setNotice({ kind: "ok", text: "Course updated." }); }} />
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
    <section className="space-y-3 rounded-xl border border-line bg-panel p-4" aria-labelledby="roster-title">
      <div className="flex flex-wrap items-center gap-2">
        <Users size={14} className="text-accent" aria-hidden="true" />
        <h2 id="roster-title" className="flex-1 text-sm font-semibold text-fg">
          Students{members ? <span className="ml-1.5 font-normal text-fg-muted">{members.length}</span> : null}
        </h2>
        {members && members.length > 5 && (
          <label className="relative">
            <span className="sr-only">Search students</span>
            <Search size={12} className="absolute left-2 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
            <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search"
              className="w-40 rounded-md border border-line bg-panel py-1 pl-6 pr-2 text-xs text-fg outline-none focus:border-accent" />
          </label>
        )}
      </div>

      {!archived && (
        <form onSubmit={add} className="flex flex-col gap-1" noValidate>
          <div className="flex gap-2">
            <label className="relative flex-1">
              <span className="sr-only">Student email</span>
              <UserPlus size={13} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
              <input type="email" value={email} onChange={(e) => setEmail(e.target.value)}
                placeholder="Add a student by email" aria-invalid={addError ? true : undefined}
                className="w-full rounded-md border border-line bg-panel py-1.5 pl-8 pr-2 text-[13px] text-fg outline-none focus:border-accent aria-[invalid=true]:border-danger" />
            </label>
            <Button type="submit" size="sm" disabled={!email.trim() || adding} loading={adding}>Add</Button>
          </div>
          {addError && <p role="alert" className="text-[11px] text-danger">{addError}</p>}
          {notice && !addError && <p role="status" className="text-[11px] text-ok">{notice}</p>}
        </form>
      )}

      {loadError ? (
        <p role="alert" className="py-6 text-center text-sm text-danger">
          {loadError} <button className="underline" onClick={() => void load()}>Retry</button>
        </p>
      ) : members === null ? (
        <div className="space-y-2" aria-busy="true">
          {[0, 1, 2].map((i) => <div key={i} className="h-10 animate-pulse rounded-md bg-overlay" />)}
        </div>
      ) : members.length === 0 ? (
        <div className="rounded-lg border border-dashed border-line px-4 py-8 text-center">
          <p className="text-sm font-medium text-fg">No students yet</p>
          <p className="mt-1 text-xs text-fg-muted">
            {archived ? "This course is archived." : "Share the join code, or add students by email above."}
          </p>
        </div>
      ) : (
        <ul className="divide-y divide-line">
          {shown.map((m) => (
            <li key={m.id} className="flex items-center gap-3 py-2">
              <span aria-hidden="true"
                className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-accent-subtle text-[11px] font-semibold text-accent">
                {initials(m.full_name, m.email)}
              </span>
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-1.5 truncate text-sm font-medium text-fg">
                  {m.full_name || m.email}
                  {m.status !== "active" && (
                    <span className="rounded bg-warn/10 px-1 text-[10px] font-medium capitalize text-warn">{m.status}</span>
                  )}
                </div>
                <div className="truncate text-xs text-fg-muted">{m.email}</div>
              </div>
              <div className="hidden text-right text-[11px] text-fg-muted sm:block">
                <div>{formatDate(m.joined_at)}</div>
                <div className="text-fg-subtle">{m.added_by ? `Added by ${m.added_by}` : "Joined with code"}</div>
              </div>
              <button type="button" onClick={() => void kick(m)} disabled={removing === m.id}
                aria-label={`Remove ${m.full_name || m.email}`} title="Remove from course"
                className="rounded-md p-1.5 text-fg-muted hover:bg-danger/10 hover:text-danger disabled:opacity-50">
                <UserMinus size={14} />
              </button>
            </li>
          ))}
          {shown.length === 0 && (
            <li className="py-6 text-center text-xs text-fg-muted">No students match “{query}”.</li>
          )}
        </ul>
      )}
    </section>
  );
}

function AssignmentsPlaceholder({ manager }: { manager?: boolean }) {
  return (
    <section className="flex items-start gap-3 rounded-xl border border-dashed border-line p-4">
      <ClipboardList size={16} className="mt-0.5 shrink-0 text-fg-subtle" aria-hidden="true" />
      <div>
        <h2 className="text-sm font-semibold text-fg">Assignments</h2>
        <p className="mt-0.5 text-xs text-fg-muted">
          {manager
            ? "Assigning labs to this course's students is coming next."
            : "Labs your instructor assigns will appear here."}
        </p>
      </div>
    </section>
  );
}
