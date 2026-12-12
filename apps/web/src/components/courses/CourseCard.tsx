"use client";

import Link from "next/link";
import { Archive, ArrowUpRight, Lock, Users } from "lucide-react";
import { courseHue, type Course } from "@/lib/courses-api";

/** A small network drawing in the course's colour: the card's banner. */
export function CourseBanner({ course, className = "h-16" }: { course: Course; className?: string }) {
  const hue = courseHue(course.id);
  // Spread a few "routers" across the banner, positioned by the course id.
  const seed = [...course.id].reduce((n, ch) => n + ch.charCodeAt(0), 0);
  const nodes = [0, 1, 2, 3, 4].map((i) => ({
    x: 14 + i * 18 + ((seed >> i) % 7),
    y: 22 + (((seed >> (i + 2)) % 5) * 12),
  }));
  return (
    <div aria-hidden="true" className={"relative overflow-hidden " + className}
      style={{ background: `hsl(${hue} 45% 93%)` }}>
      <svg viewBox="0 0 100 80" preserveAspectRatio="none" className="absolute inset-0 h-full w-full">
        {nodes.slice(1).map((n, i) => (
          <line key={i} x1={nodes[i].x} y1={nodes[i].y} x2={n.x} y2={n.y}
            stroke={`hsl(${hue} 55% 55%)`} strokeWidth="0.8" strokeDasharray="2 1.5" vectorEffect="non-scaling-stroke" />
        ))}
      </svg>
      {nodes.map((n, i) => (
        <span key={i} className="absolute h-2 w-2 -translate-x-1/2 -translate-y-1/2 rounded-full border-2 bg-white"
          style={{ left: `${n.x}%`, top: `${n.y}%`, borderColor: `hsl(${hue} 60% 50%)` }} />
      ))}
    </div>
  );
}

/** Up to two initials for a person, for an avatar. */
export function personInitials(name: string, email: string): string {
  const parts = (name || email).split(/[\s@._-]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || "?";
}

export function CourseCard({ course }: { course: Course }) {
  const archived = course.status === "archived";
  const hue = courseHue(course.id);
  const teacher = course.instructor.full_name || course.instructor.email;
  return (
    <Link href={`/courses/${course.id}`}
      className="group flex flex-col overflow-hidden rounded-xl border border-line bg-panel transition-[box-shadow,border-color,transform] duration-200 hover:-translate-y-0.5 hover:border-accent hover:shadow-lg focus-visible:outline-2 focus-visible:outline-accent motion-reduce:hover:translate-y-0">
      <div className="relative">
        <CourseBanner course={course} className="h-24" />
        {course.code && (
          <span className="absolute left-3 top-3 rounded-md bg-panel/90 px-2 py-0.5 font-mono text-xs font-semibold shadow-sm"
            style={{ color: `hsl(${hue} 60% 35%)` }}>
            {course.code}
          </span>
        )}
        <span aria-hidden="true"
          className="absolute right-3 top-3 flex size-7 items-center justify-center rounded-full bg-panel/90 text-fg-muted opacity-0 shadow-sm transition-opacity group-hover:opacity-100">
          <ArrowUpRight size={14} />
        </span>
      </div>
      <div className="flex flex-1 flex-col gap-1.5 p-4">
        <div className="flex min-h-0 items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-fg-muted empty:hidden">
          {archived && (
            <span className="inline-flex items-center gap-1 rounded bg-overlay px-1.5 py-0.5 normal-case">
              <Archive size={10} aria-hidden="true" /> Archived
            </span>
          )}
          {!archived && course.can_manage && !course.join_enabled && (
            <span className="inline-flex items-center gap-1 rounded bg-warn/10 px-1.5 py-0.5 normal-case text-warn">
              <Lock size={10} aria-hidden="true" /> Joining closed
            </span>
          )}
        </div>
        <h3 className="line-clamp-2 text-base font-semibold leading-snug text-fg group-hover:text-accent">{course.name}</h3>
        {course.description && (
          <p className="line-clamp-2 text-xs leading-relaxed text-fg-muted">{course.description}</p>
        )}
        <div className="mt-auto flex items-center justify-between gap-2 border-t border-line pt-3 text-xs text-fg-muted">
          <span className="flex min-w-0 items-center gap-2">
            <span aria-hidden="true"
              className="flex size-6 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold"
              style={{ background: `hsl(${hue} 45% 93%)`, color: `hsl(${hue} 60% 35%)` }}>
              {personInitials(course.instructor.full_name, course.instructor.email)}
            </span>
            <span className="truncate">{course.can_manage ? (course.can_administer ? "You teach" : "You co-teach") : teacher}</span>
          </span>
          <span className="inline-flex shrink-0 items-center gap-1">
            <Users size={12} aria-hidden="true" />
            {course.student_count} {course.student_count === 1 ? "student" : "students"}
          </span>
        </div>
      </div>
    </Link>
  );
}
