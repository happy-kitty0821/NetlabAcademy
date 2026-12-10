"use client";

/**
 * Motion for the landing page: one switch for everything that moves by
 * itself (the visitor's reduced-motion setting, or the page's own Pause
 * button), plus small hooks for what scrolls or comes into view.
 */

import { createContext, useContext, useEffect, useRef, useState } from "react";

interface Motion {
  /** False when things should stand still. */
  moving: boolean;
  /** The visitor's system asks for reduced motion. */
  reduced: boolean;
  paused: boolean;
  setPaused: (paused: boolean) => void;
}

const MotionContext = createContext<Motion>({ moving: true, reduced: false, paused: false, setPaused: () => {} });

export const useMotion = () => useContext(MotionContext);

export function MotionRoot({ className, children }: { className?: string; children: React.ReactNode }) {
  const [reduced, setReduced] = useState(false);
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    const query = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setReduced(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  const moving = !reduced && !paused;
  return (
    <MotionContext.Provider value={{ moving, reduced, paused, setPaused }}>
      <div className={className} data-motion={moving ? "on" : "off"}>{children}</div>
    </MotionContext.Provider>
  );
}

/** Whether *ref* is on screen; with *once*, stays true after the first time. */
export function useInView(ref: React.RefObject<Element | null>, { once = false, margin = "0px" } = {}) {
  const [inView, setInView] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new IntersectionObserver(([entry]) => {
      if (entry.isIntersecting) {
        setInView(true);
        if (once) observer.disconnect();
      } else if (!once) setInView(false);
    }, { rootMargin: margin });
    observer.observe(el);
    return () => observer.disconnect();
  }, [ref, once, margin]);
  return inView;
}

/**
 * Calls *onProgress* with how far the page has scrolled through *ref*: 0 when
 * its top reaches the top of the window, 1 when its bottom reaches the
 * bottom. With *enter*, 0 is when its top comes into the window instead.
 */
export function useScrollProgress(
  ref: React.RefObject<HTMLElement | null>, onProgress: (p: number) => void, { enter = false } = {},
) {
  const callback = useRef(onProgress);
  useEffect(() => { callback.current = onProgress; });
  useEffect(() => {
    let frame = 0;
    const measure = () => {
      frame = 0;
      const el = ref.current;
      if (!el) return;
      const { top, height } = el.getBoundingClientRect();
      const view = window.innerHeight;
      const p = enter ? (view - top) / height : -top / Math.max(1, height - view);
      callback.current(Math.min(1, Math.max(0, p)));
    };
    const schedule = () => { if (!frame) frame = requestAnimationFrame(measure); };
    measure();
    window.addEventListener("scroll", schedule, { passive: true });
    window.addEventListener("resize", schedule);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", schedule);
      window.removeEventListener("resize", schedule);
    };
  }, [ref, enter]);
}
