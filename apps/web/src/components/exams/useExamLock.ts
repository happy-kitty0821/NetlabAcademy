"use client";

/**
 * The locks of an exam, for the pages it is taken on (the exam itself and the
 * lab of a lab question).
 *
 * Copying the questions and pasting text from elsewhere are refused; leaving
 * for another tab or window can only be noticed.  Each is reported, and the
 * server counts: at the exam's limit it hands the attempt in.  What the
 * student wrote or got in a console of their own lab can be copied and pasted
 * again, as it is their own work.
 *
 * Without locks the server is still told when the student leaves the page,
 * for the instructor's results.
 */

import { useCallback, useEffect, useRef, useState } from "react";
import { reportLeft, type ExamLocks, type Violation } from "@/lib/exams-api";

/** A window can lose the focus for a moment without anyone leaving. */
const BLUR_MS = 2000;
const RETRY_MS = 4000;
/** How long saving the last answers may hold up the last warning. */
const SAVE_MS = 3000;

/** Where a student's own text is: fields they type in, and consoles. */
const OWN = "input, textarea, [contenteditable=true], .xterm";
const inside = (target: EventTarget | null, selector: string) => target instanceof Element && target.closest(selector) !== null;
const tidy = (text: string) => text.replace(/\s+/g, " ").trim();

export interface ExamLock {
  /** Warnings so far. */
  count: number;
  /** The one to tell the student about now. */
  warning: Violation | null;
  dismiss: () => void;
  /** Going to a page that belongs to the exam: that isn't leaving it. */
  allowLeaving: (allowed?: boolean) => void;
}

export function useExamLock({ attemptId, locks, warnings, active, save, onSubmitted }: {
  attemptId: string | undefined;
  locks: ExamLocks;
  /** How many the server had counted when the page opened. */
  warnings: number;
  /** The attempt is running, and it is the student's own. */
  active: boolean;
  /** Save what isn't yet, before the warning that hands the attempt in. */
  save: () => Promise<unknown>;
  /** The server has handed the attempt in. */
  onSubmitted: () => void;
}): ExamLock {
  const { lock_copy: copyLock, lock_tabs: tabLock, lock_limit: limit } = locks;
  const [count, setCount] = useState(warnings);
  const [warning, setWarning] = useState<Violation | null>(null);
  const allowed = useRef(false);
  const unloading = useRef(false);
  const ended = useRef(false);
  const now = useRef({ save, onSubmitted, count, limit });
  useEffect(() => { now.current = { save, onSubmitted, count, limit }; });
  useEffect(() => { setCount((n) => Math.max(n, warnings)); }, [warnings]);

  const report = useCallback(async (what: Violation) => {
    if (!attemptId || ended.current) return;
    const key = Math.random().toString(36).slice(2) + Date.now().toString(36);
    const { count: before, limit: most, save: saveNow } = now.current;
    if (most !== null && before + 1 >= most && !unloading.current) {
      await Promise.race([saveNow().catch(() => undefined), new Promise((r) => setTimeout(r, SAVE_MS))]);
    }
    for (;;) {
      try {
        const res = await reportLeft(attemptId, what, key);
        if (!res || ended.current) return;
        setCount((n) => Math.max(n, res.warnings));
        if (res.submitted) {
          ended.current = true;
          setWarning(null);
          now.current.onSubmitted();
        } else if (res.warnings > before) {
          setWarning(what);
        }
        return;
      } catch (err) {
        // An answer that says no is final; no connection is tried again.
        if ((err as { error?: unknown })?.error) return;
        await new Promise((r) => setTimeout(r, RETRY_MS));
        if (ended.current) return;
      }
    }
  }, [attemptId]);

  // ── Leaving ───────────────────────────────────────────────────────────────
  useEffect(() => {
    if (!active) return;
    let away = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const gone = () => {
      clearTimeout(timer);
      if (away) return;
      away = true;
      void report("left");
    };
    const onVisibility = () => {
      if (document.visibilityState === "hidden") gone();
      else if (!tabLock || document.hasFocus()) away = false;
    };
    const onBlur = () => {
      clearTimeout(timer);
      timer = setTimeout(() => { if (!document.hasFocus()) gone(); }, BLUR_MS);
    };
    const onFocus = () => { clearTimeout(timer); away = false; };
    const onPageHide = () => { unloading.current = true; };
    const onPageShow = () => { unloading.current = false; };
    document.addEventListener("visibilitychange", onVisibility);
    window.addEventListener("pagehide", onPageHide);
    window.addEventListener("pageshow", onPageShow);
    if (tabLock) {
      window.addEventListener("blur", onBlur);
      window.addEventListener("focus", onFocus);
    }
    return () => {
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", onVisibility);
      window.removeEventListener("pagehide", onPageHide);
      window.removeEventListener("pageshow", onPageShow);
      window.removeEventListener("blur", onBlur);
      window.removeEventListener("focus", onFocus);
    };
  }, [active, tabLock, report]);

  // Another page of the app (the menu, a link, the Back button).
  const here = useRef(false);
  useEffect(() => {
    here.current = true;
    const page = window.location.pathname;
    return () => {
      here.current = false;
      if (!active || !tabLock) return;
      // React may take the page away and put it straight back, and the
      // review after handing in has the same address.
      setTimeout(() => {
        if (!here.current && !allowed.current && window.location.pathname !== page) void report("left");
      }, 0);
    };
  }, [active, tabLock, report]);

  // A phone that turns its screen off while the student reads isn't leaving.
  useEffect(() => {
    if (!active || !tabLock || !("wakeLock" in navigator)) return;
    let lock: WakeLockSentinel | null = null;
    let over = false;
    const keep = async () => {
      if (document.visibilityState !== "visible") return;
      try {
        lock = await navigator.wakeLock.request("screen");
        if (over) void lock.release();
      } catch {
        // Not allowed here, or the battery is low: the screen may turn off.
      }
    };
    void keep();
    document.addEventListener("visibilitychange", keep);
    return () => {
      over = true;
      document.removeEventListener("visibilitychange", keep);
      void lock?.release().catch(() => undefined);
    };
  }, [active, tabLock]);

  // ── Copying and pasting ───────────────────────────────────────────────────
  useEffect(() => {
    if (!active || !copyLock) return;
    let own: string | null = null;
    const onCopy = (e: ClipboardEvent) => {
      if (inside(e.target, OWN)) {
        // After a console has put its selection in the clipboard itself.
        const field = e.target;
        own = e.clipboardData?.getData("text/plain")
          || (field instanceof HTMLInputElement || field instanceof HTMLTextAreaElement
            ? field.value.slice(field.selectionStart ?? 0, field.selectionEnd ?? 0) : String(window.getSelection() ?? ""));
        return;
      }
      if (!String(window.getSelection() ?? "").trim()) return;
      e.preventDefault();
      void report("copy");
    };
    const onPaste = (e: ClipboardEvent) => {
      const text = e.clipboardData?.getData("text/plain") ?? "";
      if (own !== null && tidy(text) === tidy(own)) return;
      e.preventDefault();
      e.stopImmediatePropagation();
      if (text && inside(e.target, OWN)) void report("paste");
    };
    // Dragging text out of a question, or into a field from elsewhere.
    const onDragStart = (e: DragEvent) => {
      if (!inside(e.target, "[draggable=true]") && !inside(e.target, OWN)) e.preventDefault();
    };
    const onDrop = (e: DragEvent) => { if (inside(e.target, "input, textarea, .xterm")) e.preventDefault(); };
    const onMenu = (e: MouseEvent) => { if (inside(e.target, "[data-exam-question]") && !inside(e.target, OWN)) e.preventDefault(); };
    document.addEventListener("copy", onCopy);
    document.addEventListener("cut", onCopy);
    document.addEventListener("paste", onPaste, true);
    document.addEventListener("dragstart", onDragStart);
    document.addEventListener("drop", onDrop, true);
    document.addEventListener("contextmenu", onMenu);
    return () => {
      document.removeEventListener("copy", onCopy);
      document.removeEventListener("cut", onCopy);
      document.removeEventListener("paste", onPaste, true);
      document.removeEventListener("dragstart", onDragStart);
      document.removeEventListener("drop", onDrop, true);
      document.removeEventListener("contextmenu", onMenu);
    };
  }, [active, copyLock, report]);

  const dismiss = useCallback(() => setWarning(null), []);
  const allowLeaving = useCallback((value = true) => { allowed.current = value; }, []);
  return { count, warning, dismiss, allowLeaving };
}
