/**
 * Platform settings (/api/v1/settings/): changed by administrators on the
 * admin Settings page; the public part tells the sign-in pages whether
 * anyone may create an account.
 */

"use client";

import { useEffect, useState } from "react";
import { apiFetch } from "./api";

export interface PlatformSettings {
  /** Anyone may create a student account on the sign-up page. */
  allow_self_registration: boolean;
  updated_at: string | null;
  updated_by: string;
}

export function getPlatformSettings(): Promise<PlatformSettings> {
  return apiFetch("/settings/");
}

export function updatePlatformSettings(changes: Partial<Pick<PlatformSettings, "allow_self_registration">>): Promise<PlatformSettings> {
  return apiFetch("/settings/", { method: "PATCH", body: JSON.stringify(changes) });
}

export function getPublicSettings(): Promise<{ allow_self_registration: boolean }> {
  return apiFetch("/settings/public/", { authenticated: false });
}

/**
 * Whether anyone may create an account: null while loading.  If the API
 * can't be reached the sign-up links stay (the API refuses sign-up anyway
 * while it is closed).
 */
export function useRegistrationOpen(): boolean | null {
  const [open, setOpen] = useState<boolean | null>(null);
  useEffect(() => {
    let live = true;
    getPublicSettings()
      .then((s) => { if (live) setOpen(s.allow_self_registration); })
      .catch(() => { if (live) setOpen(true); });
    return () => { live = false; };
  }, []);
  return open;
}
