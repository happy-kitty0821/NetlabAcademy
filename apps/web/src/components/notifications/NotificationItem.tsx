"use client";

/** One notification row, used by the bell's dropdown and the full page. */

import { Award, CalendarClock, ClipboardCheck, ClipboardList, FileQuestion, Inbox, Megaphone, RotateCcw, UserPlus, Users, type LucideIcon } from "lucide-react";
import { timeAgo, type AppNotification, type NotificationKind } from "@/lib/notifications-api";

const KIND: Record<NotificationKind, { icon: LucideIcon; tone: string }> = {
  course_added: { icon: UserPlus, tone: "bg-accent-subtle text-accent" },
  student_joined: { icon: Users, tone: "bg-accent-subtle text-accent" },
  assignment_published: { icon: ClipboardList, tone: "bg-warn/10 text-warn" },
  work_turned_in: { icon: Inbox, tone: "bg-ok/10 text-ok" },
  work_returned: { icon: Award, tone: "bg-violet-50 text-violet-700" },
  extension_granted: { icon: CalendarClock, tone: "bg-warn/10 text-warn" },
  announcement: { icon: Megaphone, tone: "bg-accent-subtle text-accent" },
  exam_published: { icon: FileQuestion, tone: "bg-warn/10 text-warn" },
  exam_submitted: { icon: Inbox, tone: "bg-ok/10 text-ok" },
  exam_allowance: { icon: CalendarClock, tone: "bg-warn/10 text-warn" },
  exam_points: { icon: Award, tone: "bg-accent-subtle text-accent" },
  question_review: { icon: ClipboardCheck, tone: "bg-warn/10 text-warn" },
  question_reviewed: { icon: ClipboardCheck, tone: "bg-ok/10 text-ok" },
  lab_reset: { icon: RotateCcw, tone: "bg-warn/10 text-warn" },
};

export function NotificationItem({ notification: n, onOpen, compact }: {
  notification: AppNotification;
  onOpen: (n: AppNotification) => void;
  compact?: boolean;
}) {
  const { icon: Icon, tone } = KIND[n.kind] ?? KIND.course_added;
  return (
    <button type="button" onClick={() => onOpen(n)}
      className={"group flex w-full items-start gap-3 text-left transition-colors hover:bg-overlay " +
        (compact ? "px-3 py-2.5" : "rounded-lg px-3 py-3")}>
      <span aria-hidden="true" className={"mt-0.5 flex size-8 shrink-0 items-center justify-center rounded-full " + tone}>
        <Icon size={15} />
      </span>
      <span className="min-w-0 flex-1">
        <span className={"block text-[13px] leading-snug " + (n.read ? "text-fg-muted" : "font-semibold text-fg")}>
          {n.title}
        </span>
        {n.body && <span className="mt-0.5 block truncate text-xs text-fg-muted">{n.body}</span>}
        <span className="mt-0.5 block text-[11px] text-fg-subtle" title={new Date(n.created_at).toLocaleString()}>
          {timeAgo(n.created_at)}
        </span>
      </span>
      {!n.read && <span className="mt-2 size-2 shrink-0 rounded-full bg-accent" aria-label="Unread" />}
    </button>
  );
}
