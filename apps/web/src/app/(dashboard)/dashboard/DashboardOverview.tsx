"use client";

/**
 * The dashboard: what needs your attention next, by role.
 *
 * - Students: work to do (missing first, then soonest due), exams to take,
 *   recent grades, their courses.
 * - Instructors: turned-in work waiting for review, assignments due next,
 *   their courses.
 * - Admins: platform numbers with links to act on them (and the instructor
 *   view for any course they teach).
 *
 * Everyone also gets their recently edited labs and quick links.
 */

import Link from "next/link";
import { useEffect, useState, type ReactNode } from "react";
import {
  AlertTriangle, ArrowRight, ArrowUpRight, Award, BookOpen, CalendarClock, ChevronRight, ClipboardList, FileQuestion,
  FlaskConical, Inbox, KeyRound, Network, Plus, Shapes, UserCog, Users, type LucideIcon,
} from "lucide-react";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { StateChip } from "@/components/courses/assignments/StateChip";
import { useAuth } from "@/lib/auth-context";
import { assignmentHref, dueRelative, formatDue } from "@/lib/assignments-api";
import { courseHue } from "@/lib/courses-api";
import { getDashboard, type Dashboard, type ExamItem, type ReviewItem, type TodoItem } from "@/lib/dashboard-api";
import { examHref, minutesText, plural } from "@/lib/exams-api";
import { listLabs, type LabSummary } from "@/lib/lab-api";
import { useNotifications } from "@/lib/notifications-context";
import { timeAgo } from "@/lib/notifications-api";

export function DashboardOverview() {
  const { user } = useAuth();
  const [data, setData] = useState<Dashboard | null>(null);
  const [dataError, setDataError] = useState(false);
  const [labs, setLabs] = useState<LabSummary[] | null>(null);
  const [labsError, setLabsError] = useState(false);
  // A new notification (work turned in, a grade…) usually changes the lists.
  const { latest_at } = useNotifications();

  useEffect(() => {
    getDashboard().then((d) => { setData(d); setDataError(false); }).catch(() => setDataError(true));
  }, [latest_at]);

  useEffect(() => {
    listLabs()
      .then((list) => setLabs([...list].sort((a, b) => b.updated_at.localeCompare(a.updated_at))))
      .catch(() => setLabsError(true));
  }, []);

  const role = data?.role ?? user?.role;
  const teaches = !!data && (data.to_review.length > 0 || data.upcoming.length > 0);

  // The most urgent thing gets a card of its own; the list below has the rest.
  const nextUp = role === "student" ? data?.todo[0] : undefined;
  const reviewNext = role !== "student" ? data?.to_review[0] : undefined;

  return (
    <>
      <Greeting data={data} role={role} />

      {dataError && (
        <p role="alert" className="rounded-md border border-danger bg-danger/5 px-3 py-2 text-sm text-danger">
          Couldn&apos;t load your courses and assignments. Is the API server running?
        </p>
      )}

      <Tiles data={data} labs={labs} role={role} />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <div className="space-y-5 lg:col-span-2">
          {nextUp && <NextUp item={nextUp} />}
          {reviewNext && <ReviewNext item={reviewNext} total={data?.to_review_count ?? 0} />}
          {role === "student" && <TodoCard data={data} skip={nextUp?.id} />}
          {role === "student" && !!data?.exams.length && <ExamsCard exams={data.exams} />}
          {role === "instructor" && <ReviewCard data={data} />}
          {role === "instructor" && <UpcomingCard data={data} />}
          {role === "admin" && <AdminCard data={data} />}
          {role === "admin" && teaches && <ReviewCard data={data} />}
          <RecentLabs labs={labs} error={labsError} />
        </div>
        <div className="space-y-5">
          {role === "student" && <GradesCard data={data} />}
          {(role !== "admin" || !!data?.courses.length) && <CoursesCard data={data} role={role} />}
          <JumpTo role={role} />
        </div>
      </div>
    </>
  );
}

// ── Tiles ────────────────────────────────────────────────────────────────────

interface Tile {
  label: string;
  value?: number;
  icon: LucideIcon;
  /** Text colour and the matching tint behind the icon. */
  color: string;
  note?: ReactNode;
  href?: string;
}

const TINT: Record<string, string> = {
  "text-accent": "bg-accent-subtle",
  "text-ok": "bg-ok/10",
  "text-warn": "bg-warn/10",
  "text-danger": "bg-danger/10",
};

// ── Greeting ─────────────────────────────────────────────────────────────────

function partOfDay(): string {
  const h = new Date().getHours();
  return h < 5 ? "Good evening" : h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
}

function Greeting({ data, role }: { data: Dashboard | null; role?: string }) {
  const { user } = useAuth();
  const [hello, setHello] = useState("Welcome back");
  // The time of day is the browser's: worked out after the first render.
  useEffect(() => setHello(partOfDay()), []);
  const today = new Date().toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" });
  const missing = data?.todo.filter((t) => t.state === "missing").length ?? 0;
  const week = Date.now() + 7 * 86_400_000;
  const dueSoon = data?.todo.filter((t) => t.due_at && new Date(t.due_at).getTime() >= Date.now()
    && new Date(t.due_at).getTime() < week).length ?? 0;
  const summary = !data ? "" : role === "student"
    ? [dueSoon ? `${dueSoon} due this week` : "Nothing due this week", missing ? `${missing} missing` : ""]
        .filter(Boolean).join(" · ")
    : role === "instructor"
      ? data.to_review_count ? `${data.to_review_count} turned in, waiting for review` : "Nothing waiting for review"
      : data.stats ? `${data.stats.users} accounts, ${data.stats.courses} active courses` : "";

  return (
    <section className="flex flex-col gap-4 rounded-xl border border-line bg-panel px-5 py-5 sm:flex-row sm:items-center sm:justify-between">
      <div className="min-w-0">
        <p className="text-xs font-medium uppercase tracking-wide text-fg-subtle">{today}</p>
        <h1 className="mt-1 text-2xl font-semibold tracking-tight text-fg">
          {hello}{user?.first_name ? `, ${user.first_name}` : ""}
        </h1>
        <p className="mt-1 min-h-5 text-sm text-fg-muted">
          {summary || "What needs your attention next."}
        </p>
      </div>
      <div className="flex shrink-0 flex-wrap gap-2">
        {role === "student" && (
          <Button as="a" variant="secondary" href="/courses/join" data-ripple>
            <KeyRound size={14} aria-hidden="true" /> Join a course
          </Button>
        )}
        {role !== "student" && (
          <Button as="a" variant="secondary" href="/courses" data-ripple>
            <BookOpen size={14} aria-hidden="true" /> Courses
          </Button>
        )}
        <Button as="a" href="/labs/workspace?new=1" data-ripple>
          <Plus size={14} aria-hidden="true" /> New lab
        </Button>
      </div>
    </section>
  );
}

// ── Spotlight ────────────────────────────────────────────────────────────────

/** Days, hours or minutes until (or since) a time, as a short figure. */
function countdown(iso: string): { value: string; unit: string; past: boolean } {
  const ms = new Date(iso).getTime() - Date.now();
  const past = ms < 0;
  const mins = Math.abs(ms) / 60_000;
  if (mins < 90) return { value: String(Math.max(1, Math.round(mins))), unit: "min", past };
  const hours = mins / 60;
  if (hours < 36) return { value: String(Math.round(hours)), unit: Math.round(hours) === 1 ? "hour" : "hours", past };
  const days = Math.round(hours / 24);
  return { value: String(days), unit: days === 1 ? "day" : "days", past };
}

function NextUp({ item }: { item: TodoItem }) {
  const hue = courseHue(item.course.id);
  const left = item.due_at ? countdown(item.due_at) : null;
  const urgent = left && (left.past || left.unit !== "days");
  return (
    <section aria-labelledby="next-up" className="relative overflow-hidden rounded-xl border border-line bg-panel">
      <span aria-hidden="true" className="absolute inset-y-0 left-0 w-1.5" style={{ background: `hsl(${hue} 65% 50%)` }} />
      <div className="flex flex-col gap-4 py-4 pl-6 pr-5 sm:flex-row sm:items-center">
        <div className="min-w-0 flex-1">
          <p id="next-up" className="text-[11px] font-semibold uppercase tracking-wide text-accent">Next up</p>
          <h2 className="mt-1 truncate text-lg font-semibold text-fg">{item.title}</h2>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-fg-muted">
            <CourseTag {...item.course} />
            <span>{item.points} pts</span>
            {item.due_at && <><span aria-hidden="true">·</span><span>{formatDue(item.due_at)}</span></>}
            <StateChip state={item.state} />
          </div>
        </div>
        {left && (
          <div className={"shrink-0 text-center sm:px-4 " + (urgent ? "text-danger" : "text-fg")}>
            <p className="text-3xl font-semibold leading-none tabular-nums">{left.value}</p>
            <p className="mt-1 text-[11px] text-fg-muted">{left.unit} {left.past ? "overdue" : "left"}</p>
          </div>
        )}
        <Button as="a" href={assignmentHref(item.course.id, item.id)} data-ripple className="shrink-0">
          Open <ArrowRight size={14} aria-hidden="true" />
        </Button>
      </div>
    </section>
  );
}

function ReviewNext({ item, total }: { item: ReviewItem; total: number }) {
  return (
    <section aria-labelledby="review-next" className="relative overflow-hidden rounded-xl border border-line bg-panel">
      <span aria-hidden="true" className="absolute inset-y-0 left-0 w-1.5 bg-ok" />
      <div className="flex flex-col gap-4 py-4 pl-6 pr-5 sm:flex-row sm:items-center">
        <div className="min-w-0 flex-1">
          <p id="review-next" className="text-[11px] font-semibold uppercase tracking-wide text-ok">Ready to grade</p>
          <h2 className="mt-1 truncate text-lg font-semibold text-fg">{item.title}</h2>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-fg-muted">
            <CourseTag {...item.course} />
            {item.oldest_turned_in_at && <span>oldest turned in {timeAgo(item.oldest_turned_in_at)}</span>}
          </div>
        </div>
        <div className="shrink-0 text-center sm:px-4">
          <p className="text-3xl font-semibold leading-none tabular-nums text-fg">{item.turned_in}</p>
          <p className="mt-1 text-[11px] text-fg-muted">of {total} to review</p>
        </div>
        <Button as="a" href={assignmentHref(item.course.id, item.id)} data-ripple className="shrink-0">
          Review <ArrowRight size={14} aria-hidden="true" />
        </Button>
      </div>
    </section>
  );
}

function Tiles({ data, labs, role }: { data: Dashboard | null; labs: LabSummary[] | null; role?: string }) {
  const s = data?.stats;
  const missing = data?.todo.filter((t) => t.state === "missing").length ?? 0;
  const tiles: Tile[] =
    role === "admin" ? [
      { label: "Active students", value: s?.students, icon: Users, color: "text-accent", href: "/admin/users?role=student" },
      { label: "Instructors", value: s?.instructors, icon: UserCog, color: "text-ok", href: "/admin/users?role=instructor" },
      { label: "Active courses", value: s?.courses, icon: BookOpen, color: "text-warn", href: "/admin/courses" },
      { label: "Work awaiting review", value: s?.awaiting_review, icon: Inbox, color: "text-danger" },
    ] : role === "instructor" ? [
      { label: "Turned in, to review", value: data?.to_review_count, icon: Inbox, color: "text-ok" },
      { label: "Courses you teach", value: data?.courses.filter((c) => c.teaching).length, icon: BookOpen, color: "text-accent", href: "/courses" },
      { label: "Saved labs", value: labs?.length, icon: FlaskConical, color: "text-warn", href: "/labs" },
    ] : [
      {
        label: "Assignments to do", value: data?.todo_count, icon: ClipboardList, color: "text-accent",
        note: missing > 0 ? <span className="font-semibold text-danger">{missing} missing</span> : undefined,
      },
      { label: "Your courses", value: data?.courses.length, icon: BookOpen, color: "text-ok", href: "/courses" },
      { label: "Saved labs", value: labs?.length, icon: FlaskConical, color: "text-warn", href: "/labs" },
    ];

  return (
    <div className={"grid grid-cols-1 gap-3 sm:grid-cols-2 " + (tiles.length === 4 ? "lg:grid-cols-4" : "lg:grid-cols-3")}>
      {tiles.map(({ label, value, icon: Icon, color, note, href }) => {
        const body = (
          <CardBody className="flex items-start gap-3.5 py-4">
            <div className={"flex size-10 shrink-0 items-center justify-center rounded-xl " + (TINT[color] ?? "bg-overlay")}
              aria-hidden="true">
              <Icon size={18} className={color} />
            </div>
            <div className="min-w-0 flex-1">
              <p className="text-2xl font-semibold leading-none tracking-tight text-fg tabular-nums">
                {value ?? <span className="inline-block h-6 w-10 animate-pulse rounded bg-overlay align-middle" />}
              </p>
              <p className="mt-1.5 truncate text-xs text-fg-muted">{label}{note && <> · {note}</>}</p>
            </div>
            {href && (
              <ArrowUpRight size={15} aria-hidden="true"
                className="shrink-0 text-fg-subtle transition-colors group-hover:text-accent" />
            )}
          </CardBody>
        );
        return (
          <Card key={label} className={href ? "group transition-[border-color,box-shadow] hover:border-accent hover:shadow-md" : undefined}>
            {href ? <Link href={href} className="block rounded-[inherit] focus-visible:outline-2 focus-visible:outline-accent">{body}</Link> : body}
          </Card>
        );
      })}
    </div>
  );
}

// ── Building blocks ──────────────────────────────────────────────────────────

function Section({ title, icon: Icon, count, action, children }: {
  title: string; icon: LucideIcon; count?: number; action?: ReactNode; children: ReactNode;
}) {
  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-2">
          <Icon size={14} className="text-accent" aria-hidden="true" />
          <h2 className="flex-1 text-sm font-semibold text-fg">
            {title}
            {!!count && <span className="ml-1.5 font-normal text-fg-muted">{count}</span>}
          </h2>
          {action}
        </div>
      </CardHeader>
      <CardBody>{children}</CardBody>
    </Card>
  );
}

function Loading({ rows = 3 }: { rows?: number }) {
  return (
    <ul className="space-y-3" aria-busy="true">
      {Array.from({ length: rows }, (_, i) => <li key={i} className="h-5 animate-pulse rounded bg-overlay" />)}
    </ul>
  );
}

function Empty({ icon: Icon, children }: { icon: LucideIcon; children: ReactNode }) {
  return (
    <div className="flex flex-col items-center gap-2 py-6 text-center">
      <Icon size={20} className="text-fg-subtle" aria-hidden="true" />
      <p className="max-w-xs text-sm text-fg-muted">{children}</p>
    </div>
  );
}

function CourseTag({ code, name }: { code: string; name: string }) {
  return (
    <span title={name} className="shrink-0 rounded border border-line bg-overlay px-1.5 text-[11px] font-medium text-fg-muted">
      {code || name}
    </span>
  );
}

function Due({ iso }: { iso: string | null }) {
  if (!iso) return <span>No due date</span>;
  const ms = new Date(iso).getTime() - Date.now();
  const tone = ms < 0 ? "font-medium text-danger" : ms < 2 * 86_400_000 ? "font-medium text-warn" : undefined;
  return (
    <span title={formatDue(iso)} className={tone}>
      {ms < 0 ? "Was due" : "Due"} {dueRelative(iso)}
    </span>
  );
}

/** A thin bar in the course's colour, at the start of a row. */
function CourseBar({ id }: { id: string }) {
  return (
    <span aria-hidden="true" className="h-9 w-1 shrink-0 rounded-full"
      style={{ background: `hsl(${courseHue(id)} 65% 50%)` }} />
  );
}

function Row({ href, children }: { href: string; children: ReactNode }) {
  return (
    <li>
      <Link href={href} className="group -mx-2 flex items-center gap-3 rounded-lg px-2 py-2.5 hover:bg-overlay">
        {children}
        <ChevronRight size={14} className="shrink-0 text-fg-subtle" aria-hidden="true" />
      </Link>
    </li>
  );
}

// ── Students ─────────────────────────────────────────────────────────────────

function TodoCard({ data, skip }: { data: Dashboard | null; skip?: string }) {
  const rest = data?.todo.filter((t) => t.id !== skip) ?? [];
  if (data && skip && rest.length === 0) return null;
  return (
    <Section title={skip ? "Also to do" : "To do"} icon={ClipboardList} count={skip ? rest.length : data?.todo_count}>
      {!data ? <Loading /> : rest.length === 0 ? (
        <Empty icon={ClipboardList}>
          {data.courses.length
            ? "Nothing due. New assignments from your courses show up here."
            : "Join a course to get assignments from your instructor."}
        </Empty>
      ) : (
        <ul className="divide-y divide-line">
          {rest.map((t) => (
            <Row key={t.id} href={assignmentHref(t.course.id, t.id)}>
              <CourseBar id={t.course.id} />
              <div className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-fg group-hover:text-accent">{t.title}</span>
                <div className="mt-0.5 flex flex-wrap items-center gap-1 text-[11px] text-fg-muted">
                  <CourseTag {...t.course} />
                  <CalendarClock size={11} aria-hidden="true" /> <Due iso={t.due_at} />
                  <span aria-hidden="true">·</span> {t.points} pts
                </div>
              </div>
              <StateChip state={t.state} />
            </Row>
          ))}
        </ul>
      )}
    </Section>
  );
}

function ExamsCard({ exams }: { exams: ExamItem[] }) {
  const chip = {
    in_progress: ["In progress", "border-accent/25 bg-accent-subtle text-accent"],
    open: ["Open", "border-ok/25 bg-ok/10 text-ok"],
    upcoming: ["Not open yet", "border-line bg-overlay text-fg-muted"],
  } as const;
  return (
    <Section title="Exams" icon={FileQuestion}>
      <ul className="divide-y divide-line">
        {exams.map((e) => {
          const [label, tone] = chip[e.state];
          return (
            <Row key={e.id} href={examHref(e.course.id, e.id)}>
              <div className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-fg group-hover:text-accent">{e.title}</span>
                <span className="text-[11px] text-fg-muted">
                  {[
                    e.course.name,
                    plural(e.question_count, "question"),
                    e.time_limit && minutesText(e.time_limit),
                    e.state === "upcoming" ? `opens ${dueRelative(e.opens_at)}` : e.closes_at && `closes ${dueRelative(e.closes_at)}`,
                    e.graded ? `${e.points} pts` : "practice",
                  ].filter(Boolean).join(" · ")}
                </span>
              </div>
              <span className={"shrink-0 rounded-full border px-2 py-0.5 text-[11px] font-medium " + tone}>{label}</span>
            </Row>
          );
        })}
      </ul>
    </Section>
  );
}

function GradesCard({ data }: { data: Dashboard | null }) {
  return (
    <Section title="Recent grades" icon={Award}>
      {!data ? <Loading rows={2} /> : data.recent_grades.length === 0 ? (
        <Empty icon={Award}>Grades show up here once your instructor returns your work.</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {data.recent_grades.map((g) => (
            <Row key={g.id} href={assignmentHref(g.course.id, g.id)}>
              <div className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-fg group-hover:text-accent">{g.title}</span>
                <span className="text-[11px] text-fg-muted">{g.course.code || g.course.name} · {timeAgo(g.returned_at)}</span>
              </div>
              <span className="flex w-16 shrink-0 flex-col items-end gap-1">
                <span className="text-sm font-semibold tabular-nums text-fg">
                  {g.grade !== null ? `${g.grade}/${g.points}` : "—"}
                </span>
                {g.grade !== null && g.points > 0 && (
                  <span aria-hidden="true" className="h-1 w-full overflow-hidden rounded-full bg-overlay">
                    <span className="block h-full rounded-full bg-ok"
                      style={{ width: `${Math.min(100, Math.round((g.grade / g.points) * 100))}%` }} />
                  </span>
                )}
              </span>
            </Row>
          ))}
        </ul>
      )}
    </Section>
  );
}

// ── Instructors ──────────────────────────────────────────────────────────────

function Progress({ item }: { item: ReviewItem }) {
  const done = item.turned_in + item.returned;
  const pct = item.students ? Math.round((done / item.students) * 100) : 0;
  return (
    <div className="w-28 shrink-0" title={`${item.turned_in} to review · ${item.returned} returned`}>
      <div className="text-right text-[11px] text-fg-muted">{done}/{item.students} turned in</div>
      <div className="mt-1 h-1.5 overflow-hidden rounded-full bg-overlay">
        <div className="h-full rounded-full bg-ok" style={{ width: `${pct}%` }} />
      </div>
    </div>
  );
}

function ReviewCard({ data }: { data: Dashboard | null }) {
  return (
    <Section title="To review" icon={Inbox} count={data?.to_review_count}>
      {!data ? <Loading /> : data.to_review.length === 0 ? (
        <Empty icon={Inbox}>Nothing waiting. Work your students turn in shows up here.</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {data.to_review.map((r) => (
            <Row key={r.id} href={assignmentHref(r.course.id, r.id)}>
              <CourseBar id={r.course.id} />
              <div className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-fg group-hover:text-accent">{r.title}</span>
                <div className="mt-0.5 flex flex-wrap items-center gap-1 text-[11px] text-fg-muted">
                  <CourseTag {...r.course} />
                  {r.oldest_turned_in_at && <span>Waiting since {timeAgo(r.oldest_turned_in_at)}</span>}
                </div>
              </div>
              <span className="shrink-0 rounded-full border border-ok/25 bg-ok/10 px-2 py-0.5 text-[11px] font-semibold text-ok">
                {r.turned_in} to review
              </span>
            </Row>
          ))}
        </ul>
      )}
    </Section>
  );
}

function UpcomingCard({ data }: { data: Dashboard | null }) {
  return (
    <Section title="Due next" icon={CalendarClock}>
      {!data ? <Loading rows={2} /> : data.upcoming.length === 0 ? (
        <Empty icon={CalendarClock}>No published assignments with a due date ahead.</Empty>
      ) : (
        <ul className="divide-y divide-line">
          {data.upcoming.map((u) => (
            <Row key={u.id} href={assignmentHref(u.course.id, u.id)}>
              <CourseBar id={u.course.id} />
              <div className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-fg group-hover:text-accent">{u.title}</span>
                <div className="mt-0.5 flex flex-wrap items-center gap-1 text-[11px] text-fg-muted">
                  <CourseTag {...u.course} /> <Due iso={u.due_at} />
                </div>
              </div>
              <Progress item={u} />
            </Row>
          ))}
        </ul>
      )}
    </Section>
  );
}

// ── Admins ───────────────────────────────────────────────────────────────────

interface AdminItem { icon: LucideIcon; tone: string; text: string; href: string; action: string }

function AdminCard({ data }: { data: Dashboard | null }) {
  const s = data?.stats;
  const items: AdminItem[] = [];
  if (s) {
    if (s.unenrolled_students > 0) {
      items.push({
        icon: AlertTriangle, tone: "text-warn",
        text: `${s.unenrolled_students} active ${s.unenrolled_students === 1 ? "student isn't" : "students aren't"} in any course`,
        href: "/admin/users?course=none", action: "Enrol them",
      });
    }
    if (s.suspended > 0) {
      items.push({
        icon: Users, tone: "text-fg-muted",
        text: `${s.suspended} suspended ${s.suspended === 1 ? "account" : "accounts"}`,
        href: "/admin/users?status=suspended", action: "Review",
      });
    }
    items.push({
      icon: BookOpen, tone: "text-accent",
      text: `${s.courses} active ${s.courses === 1 ? "course" : "courses"}, ${s.assignments} published ${s.assignments === 1 ? "assignment" : "assignments"}`,
      href: "/admin/courses", action: "Courses",
    });
  }

  return (
    <Section title="Platform" icon={UserCog}
      action={s && <span className="text-xs text-fg-muted">{s.users} accounts · {s.admins} {s.admins === 1 ? "admin" : "admins"}</span>}>
      {!s ? <Loading rows={2} /> : (
        <ul className="divide-y divide-line">
          {items.map(({ icon: Icon, tone, text, href, action }) => (
            <Row key={text} href={href}>
              <Icon size={15} className={"shrink-0 " + tone} aria-hidden="true" />
              <span className="min-w-0 flex-1 text-sm text-fg">{text}</span>
              <span className="hidden shrink-0 text-xs font-medium text-accent sm:inline">{action}</span>
            </Row>
          ))}
        </ul>
      )}
    </Section>
  );
}

// ── Everyone ─────────────────────────────────────────────────────────────────

function CoursesCard({ data, role }: { data: Dashboard | null; role?: string }) {
  return (
    <Section title={role === "student" ? "Your courses" : "Courses you teach"} icon={BookOpen}
      action={<Link href="/courses" className="text-xs text-accent hover:underline">All</Link>}>
      {!data ? <Loading rows={2} /> : data.courses.length === 0 ? (
        <Empty icon={BookOpen}>
          {role === "student" ? "You're not in a course yet. Ask your instructor for a join code." : "No active courses yet."}
        </Empty>
      ) : (
        <ul className="divide-y divide-line">
          {data.courses.slice(0, 6).map((c) => (
            <Row key={c.id} href={`/courses/${c.id}`}>
              <span aria-hidden="true"
                className="flex size-9 shrink-0 items-center justify-center rounded-lg text-[10px] font-bold uppercase"
                style={{ background: `hsl(${courseHue(c.id)} 45% 93%)`, color: `hsl(${courseHue(c.id)} 60% 35%)` }}>
                {(c.code || c.name).replace(/[^A-Za-z0-9]/g, "").slice(0, 3)}
              </span>
              <div className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-fg group-hover:text-accent">{c.name}</span>
                <span className="text-[11px] text-fg-muted">
                  {c.code && <>{c.code} · </>}
                  {c.teaching ? `${c.student_count} ${c.student_count === 1 ? "student" : "students"}` : c.instructor}
                </span>
              </div>
            </Row>
          ))}
        </ul>
      )}
    </Section>
  );
}

function RecentLabs({ labs, error }: { labs: LabSummary[] | null; error: boolean }) {
  return (
    <Section title="Recently edited labs" icon={FlaskConical}
      action={<Link href="/labs" className="text-xs text-accent hover:underline">All labs</Link>}>
      {error ? (
        <p className="py-6 text-center text-sm text-danger">Could not load your labs.</p>
      ) : labs === null ? <Loading /> : labs.length === 0 ? (
        <Empty icon={Shapes}>No saved labs yet. Build a topology in the workspace and save it.</Empty>
      ) : (
        <ul role="list" className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
          {labs.slice(0, 6).map((lab) => (
            <li key={lab.id}>
              <Link href={`/labs/workspace?lab=${lab.id}`} data-ripple
                className="group flex items-center gap-3 rounded-lg border border-line px-3 py-2.5 transition-colors hover:border-accent hover:bg-overlay">
                <span aria-hidden="true" className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-accent-subtle">
                  <Network size={16} className="text-accent" />
                </span>
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium text-fg group-hover:text-accent">{lab.name}</span>
                  <span className="block text-[11px] text-fg-subtle">
                    {lab.device_count} {lab.device_count === 1 ? "device" : "devices"} · {timeAgo(lab.updated_at)}
                  </span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Section>
  );
}

function JumpTo({ role }: { role?: string }) {
  return (
    <Section title="Jump to" icon={ChevronRight}>
      <div className="-mx-1 flex flex-col gap-0.5">
        <QuickLink href="/labs/workspace?new=1" icon={Plus} label="New lab" />
        <QuickLink href="/courses" icon={BookOpen} label="Courses" />
        {role === "student" && <QuickLink href="/courses/join" icon={Users} label="Join a course" />}
        {role === "admin" && <QuickLink href="/admin/users" icon={UserCog} label="Manage users" />}
      </div>
    </Section>
  );
}

function QuickLink({ href, icon: Icon, label }: { href: string; icon: LucideIcon; label: string }) {
  return (
    <Link href={href}
      className="flex items-center gap-2.5 rounded-md px-2 py-2 text-sm text-fg-muted transition-colors hover:bg-overlay hover:text-fg">
      <Icon size={14} className="text-accent" aria-hidden="true" />
      {label}
    </Link>
  );
}
