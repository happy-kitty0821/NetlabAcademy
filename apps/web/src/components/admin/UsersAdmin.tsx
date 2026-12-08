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
  AlertTriangle, BookOpen, CheckCircle2, ChevronDown, ChevronLeft, ChevronRight, FileUp, KeyRound, Mail,
  Plus, Search, Send, ShieldAlert, Shuffle, UserCheck, UserX, Users, X, type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card, CardBody } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { useConfirm } from "@/components/ui/ConfirmDialog";
import { useAuth } from "@/lib/auth-context";
import { courseLabel, listEveryCourse, type BulkEnrolResult, type Course } from "@/lib/courses-api";
import { timeAgo } from "@/lib/notifications-api";
import {
  bulkSetStatus,
  createUser,
  errorText,
  fieldErrors,
  getUserSummary,
  listUsers,
  resendInvite,
  updateUser,
  type BulkSkip,
  type ImportResult,
  type UserFilters,
  type UserSummary,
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

// Pills and avatars take their colour from the role or status; the label is
// always written out too, so nothing relies on colour alone.
const ROLE_TONE: Record<Role, string> = {
  admin: "bg-accent-subtle text-accent",
  instructor: "bg-ok/10 text-ok",
  student: "bg-overlay text-fg-muted",
};

const STATUS_TONE: Record<AccountStatus, string> = {
  active: "bg-ok/10 text-ok",
  invited: "bg-warn/10 text-warn",
  suspended: "bg-danger/10 text-danger",
  archived: "bg-overlay text-fg-subtle",
};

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

  // Counts for the tiles and role tabs; refreshed after every change.
  const [summary, setSummary] = useState<UserSummary | null>(null);
  const loadSummary = useCallback(async () => {
    try {
      setSummary(await getUserSummary());
    } catch {
      // The tiles and tabs just show no numbers.
    }
  }, []);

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

  useEffect(() => {
    if (isAdmin) void loadSummary();
  }, [isAdmin, loadSummary]);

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
      void loadSummary();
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
    await Promise.all([load(), loadCourses(), loadSummary()]);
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
  const first = count === 0 ? 0 : (page - 1) * PAGE_SIZE + 1;
  const last = Math.min(page * PAGE_SIZE, count);
  const picked = [...selected.values()];
  const nonStudents = picked.filter((u) => u.role !== "student").length;
  const courseFilter = filters.course && filters.course !== "none" ? filters.course : undefined;
  const skeleton = loading && users.length === 0;

  const setFilter = (changes: Partial<UserFilters>) => setFilters((f) => ({ ...f, ...changes, page: 1 }));

  // The filters other than role (the tabs show that one), as removable chips.
  const chips: { key: string; label: string; clear: () => void }[] = [];
  if (filters.search) {
    chips.push({ key: "search", label: `Matching “${filters.search}”`,
      clear: () => { setSearchInput(""); setFilter({ search: "" }); } });
  }
  if (filters.status) {
    chips.push({ key: "status", label: STATUSES.find((s) => s.value === filters.status)?.label ?? filters.status,
      clear: () => setFilter({ status: "" }) });
  }
  if (filters.course) {
    const course = courses.find((c) => c.id === filters.course);
    chips.push({ key: "course",
      label: filters.course === "none" ? "Not in any course" : course ? courseLabel(course) : "One course",
      clear: () => setFilter({ course: "" }) });
  }
  const filtered = chips.length > 0 || Boolean(filters.role);
  function clearFilters() {
    setSearchInput("");
    setFilters({ search: "", role: "", status: "", course: "", page: 1 });
  }

  const tiles: { label: string; value?: number; icon: LucideIcon; tone: string; on: boolean; toggle: () => void }[] = [
    { label: "Active accounts", value: summary?.statuses.active, icon: UserCheck, tone: STATUS_TONE.active,
      on: filters.status === "active", toggle: () => setFilter({ status: filters.status === "active" ? "" : "active" }) },
    { label: "Invited, not signed up", value: summary?.statuses.invited, icon: Send, tone: STATUS_TONE.invited,
      on: filters.status === "invited", toggle: () => setFilter({ status: filters.status === "invited" ? "" : "invited" }) },
    { label: "Suspended", value: summary?.statuses.suspended, icon: UserX, tone: STATUS_TONE.suspended,
      on: filters.status === "suspended", toggle: () => setFilter({ status: filters.status === "suspended" ? "" : "suspended" }) },
    { label: "Students in no course", value: summary?.no_course, icon: BookOpen, tone: "bg-accent-subtle text-accent",
      on: filters.course === "none", toggle: () => setFilter({ course: filters.course === "none" ? "" : "none" }) },
  ];

  const roleTabs: { value: Role | ""; label: string; n?: number }[] = [
    { value: "", label: "Everyone", n: summary?.total },
    { value: "student", label: "Students", n: summary?.roles.student },
    { value: "instructor", label: "Instructors", n: summary?.roles.instructor },
    { value: "admin", label: "Administrators", n: summary?.roles.admin },
  ];

  // The controls of one person, shared by the table (wide screens) and the list (phones).
  function rowParts(u: AdminUser) {
    const self = u.id === me?.id;
    const busy = savingId === u.id || bulkBusy;
    const lockHint = self ? "You cannot change your own role or status" : undefined;
    return {
      self,
      checked: selected.has(u.id),
      box: (
        <input type="checkbox" className={checkboxClass} checked={selected.has(u.id)} disabled={self}
          title={lockHint} aria-label={`Select ${u.email}`} onChange={() => toggle(u)} />
      ),
      role: (
        <PillSelect label={`Role for ${u.email}`} value={u.role} tone={ROLE_TONE[u.role]}
          disabled={self || busy} locked={self} title={lockHint}
          onChange={(role) => void changeUser(u, { role: role as Role })}>
          {ROLES.map((r) => <option key={r.value} value={r.value}>{r.label}</option>)}
        </PillSelect>
      ),
      status: (
        <PillSelect label={`Status for ${u.email}`} value={u.status} tone={STATUS_TONE[u.status]}
          disabled={self || busy} locked={self} title={lockHint}
          onChange={(status) => void changeUser(u, { status: status as AccountStatus })}>
          {STATUSES.map((st) => <option key={st.value} value={st.value}>{st.label}</option>)}
        </PillSelect>
      ),
      resend: u.status === "invited" && (
        <button type="button" disabled={busy} onClick={() => void resend(u)}
          className="inline-flex items-center gap-1 text-xs font-medium text-accent hover:underline disabled:opacity-60">
          <Send size={11} aria-hidden="true" /> Resend invite
        </button>
      ),
      seen: (
        <span title={u.last_login ? `Last signed in ${formatDate(u.last_login)}` : "Has never signed in"}
          className={u.last_login ? "text-fg" : "text-fg-subtle"}>
          {u.last_login ? timeAgo(u.last_login) : "Never"}
        </span>
      ),
      key: (
        <button type="button" disabled={busy} onClick={() => setCredentialsFor(u)} data-ripple
          title="Sign-in details" aria-label={`Sign-in details for ${u.email}`}
          className="rounded-md p-1.5 text-fg-muted hover:bg-overlay hover:text-fg disabled:opacity-50">
          <KeyRound size={14} aria-hidden="true" />
        </button>
      ),
    };
  }

  return (
    <div className="space-y-5 pb-16">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h1 className="text-xl font-semibold text-fg">User Management</h1>
          <p className="mt-1 text-sm text-fg-muted">
            Accounts, roles and course enrolment for everyone on the platform.
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          <Button variant="secondary" data-ripple onClick={() => { setShowImport((v) => !v); setShowCreate(false); }}>
            <FileUp size={14} aria-hidden="true" /> Import CSV
          </Button>
          <Button data-ripple onClick={() => { setShowCreate((v) => !v); setShowImport(false); }}
            variant={showCreate ? "secondary" : "primary"}>
            {showCreate ? <X size={14} aria-hidden="true" /> : <Plus size={14} aria-hidden="true" />}
            {showCreate ? "Cancel" : "Add user"}
          </Button>
        </div>
      </div>

      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4" role="group" aria-label="Quick filters">
        {tiles.map(({ label, value, icon: Icon, tone, on, toggle: flip }) => (
          <button key={label} type="button" aria-pressed={on} onClick={flip} data-ripple
            className={"flex items-center gap-3 rounded-lg border bg-panel px-3 py-3 text-left transition-colors sm:px-4 sm:py-3.5 " +
              "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent " +
              (on ? "border-accent ring-1 ring-accent" : "border-line hover:border-accent/60")}>
            <span className={"hidden size-9 shrink-0 items-center justify-center rounded-lg sm:flex " + tone} aria-hidden="true">
              <Icon size={16} />
            </span>
            <span className="min-w-0">
              <span className="block text-xl font-semibold leading-none tabular-nums text-fg">
                {value ?? <span className="inline-block h-5 w-8 animate-pulse rounded bg-overlay align-middle" />}
              </span>
              <span className="mt-1 block truncate text-xs text-fg-muted">{label}</span>
            </span>
          </button>
        ))}
      </div>

      {showImport && (
        <ImportUsers
          courses={courses}
          onClose={() => setShowImport(false)}
          onImported={(result) => {
            setShowImport(false);
            setNotice(importedNotice(result));
            void Promise.all([load(), loadCourses(), loadSummary()]);
          }}
        />
      )}

      {showCreate && (
        <CreateUserForm
          onCreated={(created) => {
            setShowCreate(false);
            setNotice(createdNotice(created));
            void Promise.all([load(), loadSummary()]);
          }}
        />
      )}

      {notice && (
        <div
          role={notice.kind === "error" ? "alert" : "status"}
          className={
            "flex items-start gap-2.5 rounded-lg border px-3.5 py-2.5 text-sm " +
            (notice.kind === "error" ? "border-danger/30 bg-danger/5 text-danger" : "border-ok/30 bg-ok/5 text-ok")
          }
        >
          {notice.kind === "error"
            ? <AlertTriangle size={15} className="mt-0.5 shrink-0" aria-hidden="true" />
            : <CheckCircle2 size={15} className="mt-0.5 shrink-0" aria-hidden="true" />}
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

      <Card className="overflow-hidden">
        <div role="group" aria-label="Filter by role" className="flex gap-1 overflow-x-auto border-b border-line px-2">
          {roleTabs.map((t) => {
            const on = (filters.role ?? "") === t.value;
            return (
              <button key={t.label} type="button" aria-pressed={on} data-ripple
                onClick={() => setFilter({ role: t.value })}
                className={"relative flex shrink-0 items-center gap-1.5 whitespace-nowrap px-3 py-3 text-sm transition-colors " +
                  (on ? "font-semibold text-fg" : "text-fg-muted hover:text-fg")}>
                {t.label}
                {t.n !== undefined && (
                  <span className={"rounded-full px-1.5 py-px text-[11px] font-medium tabular-nums " +
                    (on ? "bg-accent-subtle text-accent" : "bg-overlay text-fg-muted")}>
                    {t.n}
                  </span>
                )}
                {on && <span className="absolute inset-x-2 bottom-0 h-0.5 rounded-full bg-accent" aria-hidden="true" />}
              </button>
            );
          })}
        </div>

        <div className="space-y-3 px-4 py-3">
          <div className="flex flex-wrap items-center gap-2">
            <label className="relative min-w-[200px] flex-1">
              <span className="sr-only">Search users</span>
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2 text-fg-subtle" aria-hidden="true" />
              <input
                value={searchInput}
                onChange={(e) => setSearchInput(e.target.value)}
                placeholder="Search name or email"
                className={selectClass + " w-full py-2 pl-8"}
              />
            </label>
            <label>
              <span className="sr-only">Filter by status</span>
              <select
                value={filters.status}
                onChange={(e) => setFilter({ status: e.target.value as AccountStatus | "" })}
                className={selectClass + " py-2"}
              >
                <option value="">All statuses</option>
                {STATUSES.map((st) => <option key={st.value} value={st.value}>{st.label}</option>)}
              </select>
            </label>
            <label>
              <span className="sr-only">Filter by course</span>
              <select
                value={filters.course}
                onChange={(e) => setFilter({ course: e.target.value })}
                className={selectClass + " max-w-[240px] py-2"}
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

          {chips.length > 0 && (
            <div className="flex flex-wrap items-center gap-1.5 text-xs">
              <span className="text-fg-muted">Showing</span>
              {chips.map((c) => (
                <span key={c.key} className="inline-flex items-center gap-1 rounded-full border border-line bg-overlay py-0.5 pl-2.5 pr-1 font-medium text-fg">
                  {c.label}
                  <button type="button" onClick={c.clear} aria-label={`Remove filter: ${c.label}`}
                    className="rounded-full p-0.5 text-fg-muted hover:bg-panel hover:text-fg">
                    <X size={11} aria-hidden="true" />
                  </button>
                </span>
              ))}
              <button type="button" onClick={clearFilters} className="ml-1 text-fg-muted underline hover:text-fg">
                Clear all
              </button>
            </div>
          )}
        </div>

        {loadError ? (
          <div role="alert" className="border-t border-line py-10 text-center text-sm text-danger">
            {loadError}{" "}
            <button className="underline" onClick={() => void load()}>Retry</button>
          </div>
        ) : !loading && users.length === 0 ? (
          <div className="flex flex-col items-center gap-2 border-t border-line px-4 py-14 text-center">
            <span className="flex size-10 items-center justify-center rounded-full bg-overlay text-fg-subtle" aria-hidden="true">
              <Users size={18} />
            </span>
            <p className="text-sm font-medium text-fg">No users match these filters</p>
            {filtered && (
              <Button size="sm" variant="secondary" data-ripple onClick={clearFilters}>Clear filters</Button>
            )}
          </div>
        ) : (
          <div className={"transition-opacity " + (loading && !skeleton ? "opacity-60" : "")} aria-busy={loading}>
            {/* Wide screens: a table. */}
            <div className="hidden overflow-x-auto md:block">
              <table className="w-full text-sm">
                <thead className="border-y border-line bg-overlay/60">
                  <tr className="text-left text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
                    <th className="w-10 py-2.5 pl-4 pr-2">
                      <input ref={pageBox} type="checkbox" className={checkboxClass}
                        aria-label="Select everyone on this page"
                        checked={allOnPage} disabled={selectable.length === 0} onChange={togglePage} />
                    </th>
                    <th className="py-2.5 pr-3">User</th>
                    <th className="py-2.5 pr-3">Role</th>
                    <th className="py-2.5 pr-3">Status</th>
                    <th className="py-2.5 pr-3">Courses</th>
                    <th className="whitespace-nowrap py-2.5 pr-3">Last sign-in</th>
                    <th className="py-2.5 pr-4"><span className="sr-only">Sign-in details</span></th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {skeleton && Array.from({ length: 6 }, (_, i) => (
                    <tr key={i}>
                      <td colSpan={7} className="px-4 py-3">
                        <div className="flex items-center gap-3">
                          <span className="size-8 animate-pulse rounded-full bg-overlay" />
                          <span className="h-3 w-1/3 animate-pulse rounded bg-overlay" />
                          <span className="ml-auto h-3 w-1/4 animate-pulse rounded bg-overlay" />
                        </div>
                      </td>
                    </tr>
                  ))}
                  {users.map((u) => {
                    const r = rowParts(u);
                    return (
                      <tr key={u.id} className={"transition-colors " + (r.checked ? "bg-accent-subtle/50" : "hover:bg-overlay/50")}>
                        <td className="py-3 pl-4 pr-2">{r.box}</td>
                        <td className="max-w-[280px] py-3 pr-3"><UserCell user={u} self={r.self} /></td>
                        <td className="py-3 pr-3">{r.role}</td>
                        <td className="py-3 pr-3">
                          <div className="flex flex-col items-start gap-1">{r.status}{r.resend}</div>
                        </td>
                        <td className="py-3 pr-3"><CourseChips user={u} /></td>
                        <td className="whitespace-nowrap py-3 pr-3 text-xs">
                          {r.seen}
                          <div className="mt-0.5 text-[11px] text-fg-subtle">Joined {formatDate(u.date_joined)}</div>
                        </td>
                        <td className="py-3 pr-4 text-right">{r.key}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>

            {/* Phones: one card per person. */}
            <ul className="divide-y divide-line border-t border-line md:hidden">
              {skeleton && Array.from({ length: 4 }, (_, i) => (
                <li key={i} className="flex items-center gap-3 px-4 py-4">
                  <span className="size-8 animate-pulse rounded-full bg-overlay" />
                  <span className="h-3 w-1/2 animate-pulse rounded bg-overlay" />
                </li>
              ))}
              {users.map((u) => {
                const r = rowParts(u);
                return (
                  <li key={u.id} className={"flex gap-3 px-4 py-3 " + (r.checked ? "bg-accent-subtle/50" : "")}>
                    <div className="pt-2.5">{r.box}</div>
                    <div className="min-w-0 flex-1 space-y-2">
                      <div className="flex items-start gap-2">
                        <div className="min-w-0 flex-1"><UserCell user={u} self={r.self} /></div>
                        {r.key}
                      </div>
                      <div className="flex flex-wrap items-center gap-2">{r.role}{r.status}{r.resend}</div>
                      <CourseChips user={u} />
                      <p className="text-[11px] text-fg-muted">
                        Last sign-in {r.seen} · Joined {formatDate(u.date_joined)}
                      </p>
                    </div>
                  </li>
                );
              })}
            </ul>
          </div>
        )}

        {!loadError && count > 0 && (
          <div className="flex flex-wrap items-center justify-between gap-2 border-t border-line px-4 py-3 text-xs text-fg-muted">
            <span>
              Showing <span className="font-medium tabular-nums text-fg">{first}–{last}</span> of{" "}
              <span className="font-medium tabular-nums text-fg">{count}</span>
            </span>
            {pages > 1 && (
              <div className="flex items-center gap-2">
                <span className="tabular-nums">Page {page} of {pages}</span>
                <Button size="sm" variant="secondary" data-ripple disabled={page <= 1 || loading} aria-label="Previous page"
                  onClick={() => setFilters((f) => ({ ...f, page: page - 1 }))}>
                  <ChevronLeft size={14} aria-hidden="true" />
                </Button>
                <Button size="sm" variant="secondary" data-ripple disabled={page >= pages || loading} aria-label="Next page"
                  onClick={() => setFilters((f) => ({ ...f, page: page + 1 }))}>
                  <ChevronRight size={14} aria-hidden="true" />
                </Button>
              </div>
            )}
          </div>
        )}
      </Card>

      {picked.length > 0 && (
        <div role="region" aria-label="Bulk actions"
          className="sticky bottom-4 z-30 flex flex-wrap items-center gap-2 rounded-xl border border-line bg-panel px-3 py-2 shadow-lg">
          <span className="rounded-full bg-accent px-2 py-0.5 text-xs font-semibold tabular-nums text-[var(--text-inverse)]">
            {picked.length}
          </span>
          <span className="text-sm font-medium text-fg">selected</span>
          {nonStudents > 0 && (
            <span className="text-xs text-fg-muted" title="Enrolling only applies to student accounts">
              ({nonStudents} not {nonStudents === 1 ? "a student" : "students"})
            </span>
          )}
          <button onClick={() => setSelected(new Map())} className="text-xs text-fg-muted underline hover:text-fg">
            Clear
          </button>
          <div className="ml-auto flex flex-wrap gap-2">
            <Button size="sm" variant="secondary" data-ripple disabled={bulkBusy} onClick={() => setComposing(true)}>
              <Mail size={13} aria-hidden="true" /> Email
            </Button>
            <Button size="sm" variant="secondary" data-ripple disabled={bulkBusy} onClick={() => setEnrolMode("enrol")}>
              <BookOpen size={13} aria-hidden="true" /> Enrol in course
            </Button>
            <Button size="sm" variant="secondary" data-ripple disabled={bulkBusy} onClick={() => setEnrolMode("move")}>
              <Shuffle size={13} aria-hidden="true" /> Move to course
            </Button>
            <Button size="sm" variant="secondary" data-ripple disabled={bulkBusy} onClick={() => void setStatusFor("active")}>
              <UserCheck size={13} aria-hidden="true" /> Activate
            </Button>
            <Button size="sm" variant="danger" data-ripple disabled={bulkBusy} onClick={() => void setStatusFor("suspended")}>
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

function initials(name: string, email: string): string {
  const parts = (name || email).split(/[\s@.]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || "?";
}

function UserCell({ user, self }: { user: AdminUser; self: boolean }) {
  return (
    <div className="flex min-w-0 items-center gap-3">
      <span aria-hidden="true"
        className={"flex size-8 shrink-0 items-center justify-center rounded-full text-[11px] font-semibold " + ROLE_TONE[user.role]}>
        {initials(user.full_name, user.email)}
      </span>
      <div className="min-w-0">
        <div className="flex items-center gap-1.5">
          <span className="truncate font-medium text-fg">{user.full_name || user.email}</span>
          {self && (
            <span className="shrink-0 rounded bg-overlay px-1.5 py-px text-[10px] font-semibold uppercase tracking-wide text-fg-muted">
              You
            </span>
          )}
        </div>
        {user.full_name && <div className="truncate text-xs text-fg-muted">{user.email}</div>}
      </div>
    </div>
  );
}

/** A native select drawn as a coloured pill, for the role and status of one person. */
function PillSelect({ label, value, tone, disabled, locked, title, onChange, children }: {
  label: string;
  value: string;
  tone: string;
  disabled: boolean;
  /** Can't be changed at all (your own account): no arrow. */
  locked: boolean;
  title?: string;
  onChange: (value: string) => void;
  children: React.ReactNode;
}) {
  return (
    <span className="relative inline-flex">
      <select aria-label={label} value={value} disabled={disabled} title={title}
        onChange={(e) => onChange(e.target.value)}
        className={"cursor-pointer appearance-none rounded-full border border-transparent py-1 pl-2.5 text-xs font-medium " +
          "transition-colors hover:border-line focus:outline-none focus-visible:ring-2 focus-visible:ring-accent " +
          "disabled:cursor-not-allowed disabled:hover:border-transparent " +
          (locked ? "pr-2.5 " : "pr-6 ") + tone}>
        {children}
      </select>
      {!locked && (
        <ChevronDown size={12} aria-hidden="true"
          className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 opacity-70" />
      )}
    </span>
  );
}

function CourseChips({ user }: { user: AdminUser }) {
  if (user.role !== "student") return <span className="text-xs text-fg-subtle">—</span>;
  if (user.courses.length === 0) return <span className="text-xs italic text-fg-subtle">No course</span>;
  const shown = user.courses.slice(0, 3);
  const more = user.courses.length - shown.length;
  return (
    <div className="flex max-w-[240px] flex-wrap gap-1">
      {shown.map((c) => (
        <span key={c.id} title={c.name}
          className="rounded-md border border-line bg-panel px-1.5 py-px font-mono text-[11px] font-medium text-fg-muted">
          {c.code || c.name}
        </span>
      ))}
      {more > 0 && (
        <span title={user.courses.slice(3).map((c) => c.name).join(", ")}
          className="rounded-md bg-overlay px-1.5 py-px text-[11px] font-medium text-fg-muted">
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
