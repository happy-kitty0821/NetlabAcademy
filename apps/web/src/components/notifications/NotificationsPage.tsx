"use client";

/** Every notification, newest first, with an Unread filter and "Load more". */

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Bell, CheckCheck } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { useNotifications } from "@/lib/notifications-context";
import { listNotifications, markAllRead, markRead, type AppNotification } from "@/lib/notifications-api";
import { errorText } from "@/lib/users-api";
import { NotificationItem } from "./NotificationItem";

export function NotificationsPage() {
  const router = useRouter();
  const { unread, latest_at, refresh } = useNotifications();
  const [onlyUnread, setOnlyUnread] = useState(false);
  const [items, setItems] = useState<AppNotification[] | null>(null);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      const res = await listNotifications({ unread: onlyUnread });
      setItems(res.results);
      setPage(1);
      setHasMore(!!res.next);
    } catch (err) {
      setError(errorText(err));
    }
  }, [onlyUnread]);

  // Reload when the filter changes or something new arrives.
  useEffect(() => { void load(); }, [load, latest_at]);

  async function more() {
    setLoadingMore(true);
    try {
      const res = await listNotifications({ unread: onlyUnread, page: page + 1 });
      setItems((list) => {
        const seen = new Set(list?.map((n) => n.id));
        return [...(list ?? []), ...res.results.filter((n) => !seen.has(n.id))];
      });
      setPage(page + 1);
      setHasMore(!!res.next);
    } catch (err) {
      setError(errorText(err));
    } finally {
      setLoadingMore(false);
    }
  }

  function open(n: AppNotification) {
    if (!n.read) {
      setItems((list) => list?.map((x) => (x.id === n.id ? { ...x, read: true } : x)) ?? null);
      void markRead(n.id).then(refresh).catch(() => undefined);
    }
    if (n.link) router.push(n.link);
  }

  async function readAll() {
    await markAllRead().catch(() => undefined);
    await refresh();
    await load();
  }

  return (
    <div className="mx-auto max-w-2xl space-y-4">
      <div className="flex items-end justify-between gap-4">
        <div>
          <h1 className="text-xl font-semibold text-fg">Notifications</h1>
          <p className="mt-1 text-sm text-fg-muted">
            {unread ? `${unread} unread` : "You're all caught up."}
          </p>
        </div>
        {unread > 0 && (
          <Button size="sm" variant="secondary" onClick={() => void readAll()}>
            <CheckCheck size={13} aria-hidden="true" /> Mark all read
          </Button>
        )}
      </div>

      <div role="tablist" aria-label="Show" className="inline-flex rounded-lg border border-line bg-panel p-0.5 text-xs">
        {([["All", false], ["Unread", true]] as const).map(([label, value]) => (
          <button key={label} role="tab" aria-selected={onlyUnread === value}
            onClick={() => { setItems(null); setOnlyUnread(value); }}
            className={"rounded-md px-3 py-1.5 font-medium " +
              (onlyUnread === value ? "bg-accent-subtle text-accent" : "text-fg-muted hover:text-fg")}>
            {label}
          </button>
        ))}
      </div>

      <div className="rounded-xl border border-line bg-panel p-1.5">
        {error ? (
          <p role="alert" className="py-10 text-center text-sm text-danger">
            {error} <button className="underline" onClick={() => void load()}>Retry</button>
          </p>
        ) : items === null ? (
          <div className="space-y-2 p-2" aria-busy="true">
            {[0, 1, 2, 3].map((i) => <div key={i} className="h-14 animate-pulse rounded-lg bg-overlay" />)}
          </div>
        ) : items.length === 0 ? (
          <div className="flex flex-col items-center gap-2 py-14 text-center">
            <Bell size={22} className="text-fg-subtle" aria-hidden="true" />
            <p className="text-sm font-medium text-fg">{onlyUnread ? "No unread notifications" : "No notifications yet"}</p>
            <p className="max-w-xs text-xs text-fg-muted">
              You&apos;ll hear about new assignments, grades, course changes and work to review here.
            </p>
          </div>
        ) : (
          <ul className="divide-y divide-line">
            {items.map((n) => <li key={n.id}><NotificationItem notification={n} onOpen={open} /></li>)}
          </ul>
        )}
        {hasMore && (
          <div className="p-2 text-center">
            <Button size="sm" variant="ghost" loading={loadingMore} disabled={loadingMore} onClick={() => void more()}>
              Load more
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
