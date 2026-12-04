"use client";

/**
 * Keeps the unread-notification count current for the whole app.
 *
 * It polls /notifications/summary/ every 30 seconds while the tab is
 * visible, and straight away when the tab comes back into view.  This is
 * the one place that knows how updates arrive: moving to server-sent events
 * or WebSockets later means changing this provider, not the bell or pages.
 */

import {
  createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode,
} from "react";
import { useAuth } from "./auth-context";
import { notificationSummary, type NotificationSummary } from "./notifications-api";

const POLL_MS = 30_000;

interface NotificationsValue extends NotificationSummary {
  /** Fetch the count now, e.g. after marking something read. */
  refresh: () => Promise<void>;
}

const NotificationsContext = createContext<NotificationsValue | null>(null);

export function NotificationsProvider({ children }: { children: ReactNode }) {
  const { user } = useAuth();
  const userId = user?.id;
  const [summary, setSummary] = useState<NotificationSummary>({ unread: 0, latest_at: null });

  const refresh = useCallback(async () => {
    if (!userId) return;
    try {
      setSummary(await notificationSummary());
    } catch {
      // Offline or signed out: keep the last count and try again later.
    }
  }, [userId]);

  useEffect(() => {
    if (!userId) {
      setSummary({ unread: 0, latest_at: null });
      return;
    }
    void refresh();
    const visible = () => document.visibilityState === "visible";
    const timer = window.setInterval(() => { if (visible()) void refresh(); }, POLL_MS);
    const onShow = () => { if (visible()) void refresh(); };
    document.addEventListener("visibilitychange", onShow);
    window.addEventListener("focus", onShow);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onShow);
      window.removeEventListener("focus", onShow);
    };
  }, [userId, refresh]);

  const value = useMemo(() => ({ ...summary, refresh }), [summary, refresh]);
  return <NotificationsContext.Provider value={value}>{children}</NotificationsContext.Provider>;
}

export function useNotifications(): NotificationsValue {
  const value = useContext(NotificationsContext);
  if (!value) throw new Error("useNotifications must be used inside <NotificationsProvider>.");
  return value;
}
