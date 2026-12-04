"use client";

/**
 * The bell in the top bar: unread count, and a dropdown with the latest
 * notifications.  Opening one marks it read and goes to what it's about.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Bell, CheckCheck } from "lucide-react";
import { useNotifications } from "@/lib/notifications-context";
import { listNotifications, markAllRead, markRead, type AppNotification } from "@/lib/notifications-api";
import { NotificationItem } from "./NotificationItem";

const SHOWN = 8;

export function NotificationBell() {
  const router = useRouter();
  const { unread, latest_at, refresh } = useNotifications();
  const [open, setOpen] = useState(false);
  const [items, setItems] = useState<AppNotification[] | null>(null);
  const [error, setError] = useState(false);
  const root = useRef<HTMLDivElement>(null);

  const load = useCallback(async () => {
    setError(false);
    try {
      setItems((await listNotifications()).results.slice(0, SHOWN));
    } catch {
      setError(true);
    }
  }, []);

  // Load when opened, and again if something new arrives while it's open.
  useEffect(() => {
    if (open) void load();
  }, [open, latest_at, load]);

  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setOpen(false); };
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  async function openItem(n: AppNotification) {
    setOpen(false);
    if (!n.read) {
      setItems((list) => list?.map((x) => (x.id === n.id ? { ...x, read: true } : x)) ?? null);
      void markRead(n.id).then(refresh).catch(() => undefined);
    }
    if (n.link) router.push(n.link);
  }

  async function readAll() {
    setItems((list) => list?.map((x) => ({ ...x, read: true })) ?? null);
    try {
      await markAllRead();
    } finally {
      await refresh();
    }
  }

  const label = unread ? `Notifications, ${unread} unread` : "Notifications";

  return (
    <div ref={root} className="relative">
      <button type="button" onClick={() => setOpen((v) => !v)} aria-label={label} title={label}
        aria-haspopup="true" aria-expanded={open}
        className={"relative rounded-md p-2 transition-colors hover:bg-overlay hover:text-fg " +
          (open ? "bg-overlay text-fg" : "text-fg-muted")}>
        <Bell size={15} className={unread ? "bell-ring" : undefined} key={latest_at ?? "none"} />
        {unread > 0 && (
          <span aria-hidden="true"
            className="absolute -right-0.5 -top-0.5 flex h-4 min-w-4 items-center justify-center rounded-full bg-danger px-1 text-[10px] font-bold leading-none text-white ring-2 ring-white">
            {unread > 9 ? "9+" : unread}
          </span>
        )}
      </button>

      {open && (
        <div role="dialog" aria-label="Notifications"
          // Fixed, not absolute: the shell's columns clip overflow.
          className="confirm-panel fixed right-3 top-[3.25rem] z-50 w-[22rem] max-w-[calc(100vw-1.5rem)] overflow-hidden rounded-xl border border-line bg-panel shadow-xl">
          <div className="flex items-center gap-2 border-b border-line px-3 py-2.5">
            <h2 className="flex-1 text-sm font-semibold text-fg">
              Notifications
              {unread > 0 && <span className="ml-1.5 font-normal text-fg-muted">{unread} new</span>}
            </h2>
            {unread > 0 && (
              <button type="button" onClick={() => void readAll()}
                className="flex items-center gap-1 rounded px-1.5 py-1 text-xs text-accent hover:bg-accent-subtle">
                <CheckCheck size={13} aria-hidden="true" /> Mark all read
              </button>
            )}
          </div>

          <div className="max-h-[26rem] overflow-y-auto">
            {error ? (
              <p className="px-4 py-8 text-center text-sm text-danger">
                Couldn&apos;t load notifications.{" "}
                <button className="underline" onClick={() => void load()}>Retry</button>
              </p>
            ) : items === null ? (
              <div className="space-y-2 p-3" aria-busy="true">
                {[0, 1, 2].map((i) => <div key={i} className="h-12 animate-pulse rounded-lg bg-overlay" />)}
              </div>
            ) : items.length === 0 ? (
              <div className="flex flex-col items-center gap-2 px-6 py-10 text-center">
                <Bell size={20} className="text-fg-subtle" aria-hidden="true" />
                <p className="text-sm font-medium text-fg">You&apos;re all caught up</p>
                <p className="text-xs text-fg-muted">New assignments, grades and course changes show up here.</p>
              </div>
            ) : (
              <ul className="divide-y divide-line">
                {items.map((n) => (
                  <li key={n.id}><NotificationItem compact notification={n} onOpen={(x) => void openItem(x)} /></li>
                ))}
              </ul>
            )}
          </div>

          <Link href="/notifications" onClick={() => setOpen(false)}
            className="block border-t border-line px-3 py-2 text-center text-xs font-medium text-accent hover:bg-overlay">
            View all notifications
          </Link>
        </div>
      )}
    </div>
  );
}
