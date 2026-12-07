"use client";

/**
 * Administrator user management backed by /api/v1/users/.
 *
 * - Search and filter by role, status and course, paginated (20 per page).
 * - Change a user's role or status inline (saved immediately).
 * - Select many users (across pages) to enrol them in a course, move them
 *   from one course to another, or activate / deactivate their accounts.
 * - Create accounts with any role (e.g. instructors).
 * - Change someone's sign-in email or password, or email them a reset link.
 * - Email the selected people.
 *
 * The API enforces everything (admin-only, no self-demotion, last-admin
 * protection, only active students are enrolled); this component mirrors
 * those rules only to explain them.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import {
  BookOpen, FileUp, KeyRound, Mail, Plus, Search, Send, ShieldAlert, Shuffle, UserCheck, UserX, Users, X,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card, CardBody } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { useAuth } from "@/lib/auth-context";
import { courseLabel, listEveryCourse, type BulkEnrolResult, type Course } from "@/lib/courses-api";
import {
  bulkSetStatus,
  createUser,
  errorText,
  fieldErrors,
  listUsers,
  resendInvite,
  updateUser,
  type BulkSkip,
  type ImportResult,
  type UserFilters,
} from "@/lib/users-api";
import type { AccountStatus, AdminUser, Role } from "@/types/api";
import { BulkEnrolDialog, type BulkEnrolMode } from "./BulkEnrolDialog";
import { ComposeEmail } from "./ComposeEmail";
import { CredentialsDialog } from "./CredentialsDialog";
import { ImportUsers } from "./ImportUsers";

const PAGE_SIZE = 20;

const ROLES: { value: Role; label: string }[] = [
  { value: "student", label: "Student" },
  { value: "instructor", label: "Instructor" },
  { value: "admin", label: "Administrator" },
];

const STATUSES: { value: AccountStatus; label: string }[] = [
  { value: "active", label: "Active" },
  { value: "invited", label: "Invited" },
  { value: "suspended", label: "Suspended" },
  { value: "archived", label: "Archived" },
];

const selectClass =
  "px-2 py-1.5 text-sm rounded-md bg-panel text-fg " +
  "border border-line focus:outline-none focus:border-accent " +
  "disabled:opacity-60 disabled:cursor-not-allowed";

const checkboxClass = "h-3.5 w-3.5 cursor-pointer accent-[var(--accent)] disabled:cursor-not-allowed";

function formatDate(iso: string | null): string {
  if (!iso) return "Never";
  return new Date(iso).toLocaleDateString(undefined, {
    year: "numeric", month: "short", day: "numeric",
  });
}

function plural(n: number, one: string, many = `${one}s`): string {
  return `${n} ${n === 1 ? one : many}`;
}

/** "a@x.com: Not a student account." lines for the notice, capped. */
function skippedLines(skipped: BulkSkip[]): string[] {
  const lines = skipped.slice(0, 5).map((s) => `${s.email ?? "Unknown account"}: ${s.reason}`);
  if (skipped.length > 5) lines.push(`…and ${skipped.length - 5} more`);
  return lines;
}

interface Notice { kind: "ok" | "error"; text: string; details?: string[] }

/** What happened to an invitation email, for the notice. */
function inviteSent(email: string, status: "queued" | "sent" | "failed" | undefined): Notice {
  if (status === "failed") {
    return { kind: "error", text: `The invitation to ${email} could not be sent. Check the Email page, then use Resend.` };
  }
  return { kind: "ok", text: `Invitation sent to ${email}.` };
}

function importedNotice(res: ImportResult): Notice {
  const s = res.summary;
  const parts = [`Imported ${plural(s.new, "new account")}`];
  if (s.existing) parts.push(`${s.existing} already existed`);
  if (s.errors) parts.push(`${plural(s.errors, "line")} with errors left out`);
  if (res.course) parts.push(`${s.enrol} enrolled in ${res.course.name}`);
  if (res.invites) {
    const sent = res.invites.sent + res.invites.queued;
    parts.push(res.invites.failed
      ? `${res.invites.failed} of ${sent + res.invites.failed} invitations could not be sent (see the Email page)`
      : `${plural(sent, "invitation")} sent`);
  }
  return { kind: res.invites?.failed ? "error" : "ok", text: parts.join(" · ") + "." };
}

function createdNotice(created: AdminUser & { invite_email_status?: "queued" | "sent" | "failed" }): Notice {
  if (created.invite_email_status) {
    const sent = inviteSent(created.email, created.invite_email_status);
    return { ...sent, text: `Created ${created.email} (${created.role}). ${sent.text}` };
  }
  return { kind: "ok", text: `Created ${created.email} (${created.role}).` };
}

export function UsersAdmin() {
  const { user: me, isLoading: authLoading } = useAuth();
  const confirm = useConfirm();

  const [filters, setFilters] = useState<UserFilters>({ search: "", role: "", status: "", course: "", page: 1 });
  const [searchInput, setSearchInput] = useState("");
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [count, setCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const [savingId, setSavingId] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [showImport, setShowImport] = useState(false);
  const [courses, setCourses] = useState<Course[]>([]);
  // Kept across pages and filters, so a selection can be built up.
  const [selected, setSelected] = useState<Map<string, AdminUser>>(new Map());
  const [enrolMode, setEnrolMode] = useState<BulkEnrolMode | null>(null);
  const [bulkBusy, setBulkBusy] = useState(false);

  const isAdmin = me?.role === "admin";

  // Only the newest request may update the list: a slow earlier one
  // (e.g. before a filter changed) must not overwrite it.
  const latestLoad = useRef(0);
  const load = useCallback(async () => {
    const id = ++latestLoad.current;
    setLoading(true);
    setLoadError(null);
    try {
      const page = await listUsers(filters);
      if (id !== latestLoad.current) return;
      setUsers(page.results);
      setCount(page.count);
    } catch (err) {
      if (id === latestLoad.current) setLoadError(errorText(err));
    } finally {
      if (id === latestLoad.current) setLoading(false);
    }
  }, [filters]);

  const loadCourses = useCallback(async () => {
    try {
      setCourses(await listEveryCourse());
    } catch {
      // The course filter and bulk enrol just have nothing to offer.
    }
  }, []);

  useEffect(() => {
    if (isAdmin) void load();
  }, [isAdmin, load]);

  useEffect(() => {
    if (isAdmin) void loadCourses();
  }, [isAdmin, loadCourses]);

  // Links such as /admin/users?course=none (from the dashboard) preset the filters.
  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    const preset: Partial<UserFilters> = {};
    const role = params.get("role");
    const status = params.get("status");
    if (role && ROLES.some((r) => r.value === role)) preset.role = role as Role;
    if (status && STATUSES.some((s) => s.value === status)) preset.status = status as AccountStatus;
    if (params.get("course")) preset.course = params.get("course") ?? "";
    if (Object.keys(preset).length) setFilters((f) => ({ ...f, ...preset, page: 1 }));
  }, []);

  // Debounce the search box into the filters.
  useEffect(() => {
    const t = setTimeout(() => {
      setFilters((f) => (f.search === searchInput ? f : { ...f, search: searchInput, page: 1 }));
    }, 300);
    return () => clearTimeout(t);
  }, [searchInput]);

  async function changeUser(target: AdminUser, changes: Partial<Pick<AdminUser, "role" | "status">>) {
    setSavingId(target.id);
    setNotice(null);
    try {
      const updated = await updateUser(target.id, changes);
      setUsers((list) => list.map((u) => (u.id === updated.id ? updated : u)));
      setSelected((sel) => (sel.has(updated.id) ? new Map(sel).set(updated.id, updated) : sel));
      setNotice({ kind: "ok", text: `Updated ${updated.email}.` });
    } catch (err) {
      setNotice({ kind: "error", text: `Could not update ${target.email}: ${errorText(err)}` });
    } finally {
      setSavingId(null);
    }
  }

  const [credentialsFor, setCredentialsFor] = useState<AdminUser | null>(null);
  const [composing, setComposing] = useState(false);

  function credentialsSaved(updated: AdminUser, notified: string[], passwordChanged: boolean) {
    setCredentialsFor(null);
    setUsers((list) => list.map((u) => (u.id === updated.id ? updated : u)));
    setSelected((sel) => (sel.has(updated.id) ? new Map(sel).set(updated.id, updated) : sel));
    const parts = [`Saved the sign-in details of ${updated.email}`];
    if (passwordChanged) parts.push("they're signed out everywhere");
    if (notified.length) parts.push(`emailed ${notified.join(" and ")}`);
    setNotice({ kind: "ok", text: parts.join(" · ") + "." });
  }

  function resetLinkSent(target: AdminUser, status: "queued" | "sent" | "failed") {
    setCredentialsFor(null);
    setNotice(status === "failed"
      ? { kind: "error", text: `The reset link to ${target.email} could not be sent. Check the Email page.` }
      : { kind: "ok", text: `Emailed ${target.email} a link to choose a new password (valid for an hour).` });
  }

  async function resend(target: AdminUser) {
    setSavingId(target.id);
    setNotice(null);
    try {
      const res = await resendInvite(target.id);
      setNotice(inviteSent(target.email, res.email_status));
    } catch (err) {
      setNotice({ kind: "error", text: `Could not resend the invitation to ${target.email}: ${errorText(err)}` });
    } finally {
      setSavingId(null);
    }
  }

  function toggle(u: AdminUser) {
    setSelected((sel) => {
      const next = new Map(sel);
      if (next.has(u.id)) next.delete(u.id); else next.set(u.id, u);
      return next;
    });
  }

  const selectable = users.filter((u) => u.id !== me?.id);
  const pageSelected = selectable.filter((u) => selected.has(u.id)).length;
  const allOnPage = selectable.length > 0 && pageSelected === selectable.length;

  function togglePage() {
    setSelected((sel) => {
      const next = new Map(sel);
      for (const u of selectable) {
        if (allOnPage) next.delete(u.id); else next.set(u.id, u);
      }
      return next;
    });
  }

  const pageBox = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (pageBox.current) pageBox.current.indeterminate = pageSelected > 0 && !allOnPage;
  }, [pageSelected, allOnPage]);

  async function afterBulk(next: Notice) {
    setNotice(next);
    setSelected(new Map());
    await Promise.all([load(), loadCourses()]);
  }

  async function setStatusFor(status: "active" | "suspended") {
    const people = [...selected.values()];
    const already = people.filter((u) => u.status === status).length;
    const deactivate = status === "suspended";
    const ok = await confirm({
      title: deactivate ? `Deactivate ${plural(people.length, "account")}?` : `Activate ${plural(people.length, "account")}?`,
      message: deactivate
        ? "They're signed out straight away and can't sign in until they're activated again. Their labs, courses and work are kept."
        : "They can sign in again with their existing password.",
      confirmLabel: deactivate ? "Deactivate" : "Activate",
      tone: deactivate ? "warning" : "accent",
      from: { label: plural(people.length, "account"), icon: Users },
      to: { label: deactivate ? "Suspended" : "Active", icon: deactivate ? UserX : UserCheck },
      details: [
        { label: "Selected", value: people.length },
        ...(already ? [{ label: deactivate ? "Already suspended" : "Already active", value: already }] : []),
      ],
      log: `%AAA-${deactivate ? 4 : 6}-${deactivate ? "SUSPEND" : "ACTIVATE"}: ${plural(people.length - already, "account")} ${deactivate ? "suspended" : "activated"}`,
    });
    if (!ok) return;
    setBulkBusy(true);
    try {
      const res = await bulkSetStatus(people.map((u) => u.id), status);
      const parts = [`${deactivate ? "Deactivated" : "Activated"} ${plural(res.updated, "account")}`];
      if (res.unchanged) parts.push(`${res.unchanged} already ${deactivate ? "suspended" : "active"}`);
      if (res.skipped.length) parts.push(`${res.skipped.length} skipped`);
      await afterBulk({ kind: "ok", text: parts.join(" · ") + ".", details: skippedLines(res.skipped) });
    } catch (err) {
      setNotice({ kind: "error", text: `Could not change the accounts: ${errorText(err)}` });
    } finally {
      setBulkBusy(false);
    }
  }

  function enrolled(res: BulkEnrolResult) {
    setEnrolMode(null);
    const target = res.course.code || res.course.name;
    const parts = [
      res.from_course
        ? `Moved ${plural(res.enrolled + res.already_enrolled, "student")} to ${target}`
        : `Enrolled ${plural(res.enrolled, "student")} in ${target}`,
    ];
    if (!res.from_course && res.already_enrolled) parts.push(`${res.already_enrolled} already in it`);
    if (res.from_course) parts.push(`${res.removed} removed from ${res.from_course.code || res.from_course.name}`);
    if (res.skipped.length) parts.push(`${res.skipped.length} skipped`);
    void afterBulk({ kind: "ok", text: parts.join(" · ") + ".", details: skippedLines(res.skipped) });
  }

  if (authLoading) return null;

  if (!isAdmin) {
    return (
      <Card>
        <CardBody>
          <div className="flex flex-col items-center gap-2 py-10 text-center">
            <ShieldAlert size={20} className="text-warn" aria-hidden="true" />
            <p className="text-sm font-medium text-fg">Administrator access required</p>
            <p className="text-xs text-fg-muted">
              Only platform administrators can manage user accounts.
            </p>
          </div>
        </CardBody>
      </Card>
    );
  }

  const pages = Math.max(1, Math.ceil(count / PAGE_SIZE));
  const page = filters.page ?? 1;
  const picked = [...selected.values()];
  const nonStudents = picked.filter((u) => u.role !== "student").length;
  const courseFilter = filters.course && filters.course !== "none" ? filters.course : undefined;

  return (
    <div className="space-y-4 pb-16">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-fg">User Management</h1>
          <p className="mt-1 text-sm text-fg-muted">
            {loading ? "Loading users…" : `${count} ${count === 1 ? "user" : "users"}`}
          </p>
        </div>
        <div className="flex flex-wrap justify-end gap-2">
        <Button variant="secondary" onClick={() => { setShowImport((v) => !v); setShowCreate(false); }}>
          <FileUp size={14} aria-hidden="true" /> Import CSV
        </Button>
        <Button onClick={() => { setShowCreate((v) => !v); setShowImport(false); }} variant={showCreate ? "secondary" : "primary"}>
          {showCreate ? <X size={14} aria-hidden="true" /> : <Plus size={14} aria-hidden="true" />}
          {showCreate ? "Cancel" : "Add user"}
        </Button>
        </div>
      </div>

      {showImport && (
        <ImportUsers
          courses={courses}
          onClose={() => setShowImport(false)}
          onImported={(result) => {
            setShowImport(false);
            setNotice(importedNotice(result));
            void Promise.all([load(), loadCourses()]);
          }}
        />
      )}

      {showCreate && (
        <CreateUserForm
          onCreated={(created) => {
            setShowCreate(false);
            setNotice(createdNotice(created));
            void load();
          }}
        />
      )}

      {notice && (
        <div
          role={notice.kind === "error" ? "alert" : "status"}
          className={
            "flex items-start gap-2 text-sm rounded-md px-3 py-2 border " +
            (notice.kind === "error"
              ? "text-danger border-danger bg-danger/5"
              : "text-ok border-ok bg-ok/5")
          }
        >
          <div className="flex-1">
            {notice.text}
            {notice.details && notice.details.length > 0 && (
              <ul className="mt-1 list-disc pl-5 text-xs text-fg-muted">
                {notice.details.map((d) => <li key={d}>{d}</li>)}
              </ul>
            )}
          </div>
          <button onClick={() => setNotice(null)} aria-label="Dismiss" className="rounded p-0.5 hover:bg-overlay">
            <X size={13} />
          </button>
        </div>
      )}

      <Card>
        <CardBody className="space-y-3">
          <div className="flex flex-wrap items-center gap-2">
            <label className="relative flex-1 min-w-[200px]">
              <span className="sr-only">Search users</span>
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
              <input
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search name or email"
                className={selectClass + " w-full pl-8"}
              />
            </label>
            <label>
              <span className="sr-only">Filter by role</span>
              <select
                value={filters.role}
                onChange={(e) => setFilters((f) => ({ ...f, role: e.target.value as Role | "", page: 1 }))}
                className={selectClass}
              >
                <option value="">All roles</option>
                {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
              </select>
            </label>
            <label>
              <span className="sr-only">Filter by status</span>
              <select
                value={filters.status}
                onChange={(e) => setFilters((f) => ({ ...f, status: e.target.value as AccountStatus | "", page: 1 }))}
                className={selectClass}
              >
                <option value="">All statuses</option>
                {STATUSES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
              </select>
            </label>
            <label>
              <span className="sr-only">Filter by course</span>
              <select
                value={filters.course}
                onChange={(e) => setFilters((f) => ({ ...f, course: e.target.value, page: 1 }))}
                className={selectClass + " max-w-[220px]"}
              >
                <option value="">All courses</option>
                <option value="none">Not in any course</option>
                {courses.map((c) => (
                  <option key={c.id} value={c.id}>
                    {courseLabel(c)}{c.status === "archived" ? " (archived)" : ""}
                  </option>
                ))}
              </select>
            </label>
          </div>

          {loadError ? (
            <div role="alert" className="text-sm text-danger py-6 text-center">
              {loadError}{" "}
              <button className="underline" onClick={() => void load()}>Retry</button>
            </div>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs uppercase tracking-wide text-fg-muted border-b border-line">
                    <th className="w-8 py-2 pr-2">
                      <input ref={pageBox} type="checkbox" className={checkboxClass}
                        aria-label="Select everyone on this page"
                        checked={allOnPage} disabled={selectable.length === 0} onChange={togglePage} />
                    </th>
                    <th className="py-2 pr-3 font-medium">User</th>
                    <th className="py-2 pr-3 font-medium">Role</th>
                    <th className="py-2 pr-3 font-medium">Status</th>
                    <th className="py-2 pr-3 font-medium">Courses</th>
                    <th className="py-2 pr-3 font-medium whitespace-nowrap">Joined</th>
                    <th className="py-2 pr-3 font-medium whitespace-nowrap">Last sign-in</th>
                    <th className="py-2 font-medium"><span className="sr-only">Sign-in details</span></th>
                  </tr>
                </thead>
                <tbody>
                  {!loading && users.length === 0 && (
                    <tr>
                      <td colSpan={8} className="py-8 text-center text-fg-muted">
                        No users match these filters.
                      </td>
                    </tr>
                  )}
                  {users.map((u) => {
                    const self = u.id === me?.id;
                    const busy = savingId === u.id || bulkBusy;
                    const lockHint = self ? "You cannot change your own role or status" : undefined;
                    const checked = selected.has(u.id);
                    return (
                      <tr key={u.id} className={"border-b border-line last:border-0 " + (checked ? "bg-accent-subtle/60" : "")}>
                        <td className="py-2.5 pr-2">
                          <input type="checkbox" className={checkboxClass} checked={checked} disabled={self}
                            title={lockHint} aria-label={`Select ${u.email}`} onChange={() => toggle(u)} />
                        </td>
                        <td className="py-2.5 pr-3">
                          <div className="font-medium text-fg">
                            {u.full_name || "—"}
                            {self && <span className="ml-1.5 text-xs text-fg-subtle">(you)</span>}
                          </div>
                          <div className="text-xs text-fg-muted">{u.email}</div>
                        </td>
                        <td className="py-2.5 pr-3">
                          <select
                            aria-label={`Role for ${u.email}`}
                            value={u.role}
                            disabled={self || busy}
                            title={lockHint}
                            onChange={(e) => void changeUser(u, { role: e.target.value as Role })}
                            className={selectClass}
                          >
                            {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
                          </select>
                        </td>
                        <td className="py-2.5 pr-3">
                          <select
                            aria-label={`Status for ${u.email}`}
                            value={u.status}
                            disabled={self || busy}
                            title={lockHint}
                            onChange={(e) => void changeUser(u, { status: e.target.value as AccountStatus })}
                            className={selectClass}
                          >
                            {STATUSES.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
                          </select>
                          {u.status === "invited" && (
                            <button
                              type="button" disabled={busy} onClick={() => void resend(u)}
                              className="mt-1 flex items-center gap-1 text-xs font-medium text-accent hover:underline disabled:opacity-60"
                            >
                              <Send size={11} aria-hidden="true" /> Resend invite
                            </button>
                          )}
                        </td>
                        <td className="py-2.5 pr-3">
                          <CourseChips user={u} />
                        </td>
                        <td className="py-2.5 pr-3 whitespace-nowrap text-fg-muted">{formatDate(u.date_joined)}</td>
                        <td className="py-2.5 pr-3 whitespace-nowrap text-fg-muted">{formatDate(u.last_login)}</td>
                        <td className="py-2.5 text-right">
                          <button type="button" disabled={busy} onClick={() => setCredentialsFor(u)}
                            title="Sign-in details" aria-label={`Sign-in details for ${u.email}`}
                            className="rounded p-1.5 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-50">
                            <KeyRound size={14} aria-hidden="true" />
                          </button>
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
              <span>Page {page} of {pages}</span>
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

      {picked.length > 0 && (
        <div role="region" aria-label="Bulk actions"
          className="sticky bottom-4 z-30 flex flex-wrap items-center gap-2 rounded-xl border border-line bg-panel px-3 py-2 shadow-lg">
          <span className="text-sm font-semibold text-fg">{picked.length} selected</span>
          {nonStudents > 0 && (
            <span className="text-xs text-fg-muted" title="Enrolling only applies to student accounts">
              ({nonStudents} not {nonStudents === 1 ? "a student" : "students"})
            </span>
          )}
          <button onClick={() => setSelected(new Map())} className="text-xs text-fg-muted underline hover:text-fg">
            Clear
          </button>
          <div className="ml-auto flex flex-wrap gap-2">
            <Button size="sm" variant="secondary" disabled={bulkBusy} onClick={() => setComposing(true)}>
              <Mail size={13} aria-hidden="true" /> Email
            </Button>
            <Button size="sm" variant="secondary" disabled={bulkBusy} onClick={() => setEnrolMode("enrol")}>
              <BookOpen size={13} aria-hidden="true" /> Enrol in course
            </Button>
            <Button size="sm" variant="secondary" disabled={bulkBusy} onClick={() => setEnrolMode("move")}>
              <Shuffle size={13} aria-hidden="true" /> Move to course
            </Button>
            <Button size="sm" variant="secondary" disabled={bulkBusy} onClick={() => void setStatusFor("active")}>
              <UserCheck size={13} aria-hidden="true" /> Activate
            </Button>
            <Button size="sm" variant="danger" disabled={bulkBusy} onClick={() => void setStatusFor("suspended")}>
              <UserX size={13} aria-hidden="true" /> Deactivate
            </Button>
          </div>
        </div>
      )}

      {enrolMode && (
        <BulkEnrolDialog mode={enrolMode} students={picked} courses={courses}
          defaultFrom={courseFilter} onClose={() => setEnrolMode(null)} onDone={enrolled} />
      )}
      {credentialsFor && (
        <CredentialsDialog user={credentialsFor} self={credentialsFor.id === me?.id}
          onClose={() => setCredentialsFor(null)} onSaved={credentialsSaved}
          onLinkSent={(status) => resetLinkSent(credentialsFor, status)} />
      )}
      {composing && (
        <ComposeEmail users={picked} courses={courses} onClose={() => setComposing(false)}
          onSent={(res) => {
            setComposing(false);
            setNotice(res.failed
              ? { kind: "error", text: `Emailed ${plural(res.recipients, "person", "people")}; ${res.failed} could not be sent (see the Email page).` }
              : { kind: "ok", text: `Emailed ${plural(res.recipients, "person", "people")}.` +
                  (res.left_out ? ` ${res.left_out} left out (not active).` : "") });
          }} />
      )}
    </div>
  );
}

function CourseChips({ user }: { user: AdminUser }) {
  if (user.role !== "student") return <span className="text-xs text-fg-subtle">—</span>;
  if (user.courses.length === 0) return <span className="text-xs text-fg-subtle">None</span>;
  const shown = user.courses.slice(0, 3);
  const more = user.courses.length - shown.length;
  return (
    <div className="flex max-w-[220px] flex-wrap gap-1">
      {shown.map((c) => (
        <span key={c.id} title={c.name}
          className="rounded border border-line bg-overlay px-1.5 text-[11px] font-medium text-fg-muted">
          {c.code || c.name}
        </span>
      ))}
      {more > 0 && (
        <span title={user.courses.slice(3).map((c) => c.name).join(", ")} className="text-[11px] text-fg-subtle">
          +{more}
        </span>
      )}
    </div>
  );
}

type CreatedUser = Awaited<ReturnType<typeof createUser>>;

function CreateUserForm({ onCreated }: { onCreated: (user: CreatedUser) => void }) {
  const [form, setForm] = useState({ email: "", first_name: "", last_name: "", role: "instructor" as Role, password: "" });
  const [invite, setInvite] = useState(true);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const set = (field: keyof typeof form) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm((f) => ({ ...f, [field]: e.target.value }));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setSubmitting(true);
    setErrors({});
    setFormError(null);
    try {
      const { password, ...rest } = form;
      onCreated(await createUser(invite ? { ...rest, invite: true } : { ...rest, password }));
    } catch (err) {
      const fields = fieldErrors(err);
      setErrors(fields);
      if (!Object.keys(fields).length) setFormError(errorText(err));
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <Card>
      <CardBody>
        <form onSubmit={submit} className="space-y-3" noValidate>
          <h2 className="text-sm font-semibold text-fg">New account</h2>
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3">
            <Input label="First name" id="new-first-name" value={form.first_name} onChange={set("first_name")} error={errors.first_name} />
            <Input label="Last name" id="new-last-name" value={form.last_name} onChange={set("last_name")} error={errors.last_name} />
            <Input label="Email" id="new-email" type="email" required value={form.email} onChange={set("email")} error={errors.email} />
            <div className="flex flex-col gap-1">
              <label htmlFor="new-role" className="text-xs font-medium text-fg-muted uppercase tracking-wide">Role</label>
              <select id="new-role" value={form.role} onChange={set("role")} className={selectClass + " py-2"}>
                {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
              </select>
            </div>
          </div>
          <fieldset className="space-y-2">
            <legend className="text-xs font-medium text-fg-muted uppercase tracking-wide">Password</legend>
            <div className="flex flex-col gap-2 sm:flex-row sm:gap-5">
              <label className="flex items-start gap-2 text-sm text-fg">
                <input type="radio" name="new-password-mode" checked={invite} onChange={() => setInvite(true)} className="mt-0.5" />
                <span>
                  Email an invitation
                  <span className="block text-xs text-fg-muted">They choose their own password from a link valid for 7 days.</span>
                </span>
              </label>
              <label className="flex items-start gap-2 text-sm text-fg">
                <input type="radio" name="new-password-mode" checked={!invite} onChange={() => setInvite(false)} className="mt-0.5" />
                <span>
                  Set a password
                  <span className="block text-xs text-fg-muted">You share it with them yourself.</span>
                </span>
              </label>
            </div>
            {!invite && (
              <div className="sm:w-1/2 sm:pr-1.5">
                <Input
                  label="Temporary password" id="new-password" type="password" autoComplete="new-password"
                  required value={form.password} onChange={set("password")} error={errors.password}
                  hint="Share it with the user privately; at least 8 characters, not too common."
                />
              </div>
            )}
            {invite && errors.password && <p role="alert" className="text-xs text-danger">{errors.password}</p>}
          </fieldset>
          {formError && <p role="alert" className="text-xs text-danger">{formError}</p>}
          <div className="flex justify-end">
            <Button type="submit" loading={submitting} disabled={submitting}>
              {invite ? "Create and send invitation" : "Create account"}
            </Button>
          </div>
        </form>
      </CardBody>
    </Card>
  );
}
