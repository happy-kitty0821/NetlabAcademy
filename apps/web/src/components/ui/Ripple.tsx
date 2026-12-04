"use client";

/**
 * Material-style press ripple.
 *
 * Opt in per element with the ``data-ripple`` attribute: a press spreads a
 * circle of the element's text colour out from the pointer, then fades it.
 * One listener on the document serves the whole app, so elements need no
 * handler of their own.  Nothing happens for disabled elements, or when the
 * user has asked for reduced motion.
 *
 * Styling lives in globals.css (``[data-ripple]`` and ``.ripple-wave``).
 */

import { useEffect } from "react";

export function RippleLayer() {
  useEffect(() => {
    const reduce = window.matchMedia("(prefers-reduced-motion: reduce)");

    function onPointerDown(e: PointerEvent) {
      if (reduce.matches || e.button !== 0) return;
      const host = (e.target as Element | null)?.closest?.("[data-ripple]") as HTMLElement | null;
      if (!host || host.matches(":disabled, [aria-disabled='true']")) return;

      const rect = host.getBoundingClientRect();
      // Big enough to cover the element from any corner.
      const size = Math.hypot(rect.width, rect.height) * 2;
      const wave = document.createElement("span");
      wave.className = "ripple-wave";
      wave.setAttribute("aria-hidden", "true");
      wave.style.width = wave.style.height = `${size}px`;
      wave.style.left = `${e.clientX - rect.left - size / 2}px`;
      wave.style.top = `${e.clientY - rect.top - size / 2}px`;
      host.appendChild(wave);
      wave.addEventListener("animationend", () => wave.remove(), { once: true });
      // animationend doesn't fire in a background tab; don't leave waves behind.
      window.setTimeout(() => wave.remove(), 1000);
    }

    document.addEventListener("pointerdown", onPointerDown);
    return () => document.removeEventListener("pointerdown", onPointerDown);
  }, []);

  return null;
}
