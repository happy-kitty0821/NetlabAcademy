"use client";

import { useCallback, useState } from "react";

/** An on/off preference kept in this browser.  Use it only in what renders after loading. */
export function useStoredFlag(key: string, initial: boolean): [boolean, (on: boolean) => void] {
  const [on, setOn] = useState(() => {
    try {
      return (window.localStorage.getItem(key) ?? String(initial)) === "true";
    } catch {
      return initial;      // storage is blocked
    }
  });
  const change = useCallback((next: boolean) => {
    setOn(next);
    try { window.localStorage.setItem(key, String(next)); } catch { /* not kept, that's all */ }
  }, [key]);
  return [on, change];
}
