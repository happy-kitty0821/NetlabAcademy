"use client";

import Link from "next/link";
import { Archive, Lock, Users } from "lucide-react";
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
      style={{ background: `linear-gradient(120deg, hsl(${hue} 70% 94%), hsl(${(hue + 40) % 360} 75% 88%))` }}>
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

export function CourseCard({ course }: { course: Course }) {
  const archived = course.status === "archived";
  return (
    <Link href={`/courses/${course.id}`}
      className="group flex flex-col overflow-hidden rounded-xl border border-line bg-panel transition-shadow hover:shadow-md focus-visible:outline-2 focus-visible:outline-accent">
      <CourseBanner course={course} />
      <div className="flex flex-1 flex-col gap-1.5 p-3.5">
        <div className="flex items-center gap-1.5 text-[11px] font-semibold uppercase tracking-wide text-fg-muted">
          {course.code && <span className="font-mono text-accent">{course.code}</span>}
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
        <h3 className="line-clamp-2 text-sm font-semibold text-fg group-hover:text-accent">{course.name}</h3>
        {course.description && (
          <p className="line-clamp-2 text-xs text-fg-muted">{course.description}</p>
        )}
        <div className="mt-auto flex items-center justify-between gap-2 pt-2 text-xs text-fg-muted">
          <span className="truncate">
            {course.can_manage ? "You teach" : course.instructor.full_name || course.instructor.email}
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
