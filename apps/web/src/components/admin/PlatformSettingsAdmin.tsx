"use client";

/**
 * Administrator platform settings (/admin/settings).  Each setting is saved
 * as soon as it is changed.
 *
 * - Self-registration: whether anyone may create a student account on the
 *   sign-up page.  Off, only administrators add people (Add user, CSV
 *   import, invitations) and the sign-up links are hidden.
 */

import { useEffect, useState } from "react";
import { ShieldAlert, UserPlus } from "lucide-react";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { useAuth } from "@/lib/auth-context";
import { getPlatformSettings, updatePlatformSettings, type PlatformSettings } from "@/lib/platform-api";
import { errorText } from "@/lib/users-api";

export function PlatformSettingsAdmin() {
  const { user, isLoading: authLoading } = useAuth();
  const isAdmin = user?.role === "admin";
  const [settings, setSettings] = useState<PlatformSettings | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);

  useEffect(() => {
    if (!isAdmin) return;
    getPlatformSettings().then(setSettings).catch((err) => setError(errorText(err)));
  }, [isAdmin]);

  async function setRegistration(allow: boolean) {
    setSaving(true);
    setError(null);
    setSaved(null);
    try {
      setSettings(await updatePlatformSettings({ allow_self_registration: allow }));
      setSaved(allow ? "Anyone can now create a student account." : "Self-registration is off: only administrators add people.");
    } catch (err) {
      setError(errorText(err));
    } finally {
      setSaving(false);
    }
  }

  if (authLoading) return null;

  if (!isAdmin) {
    return (
      <Card>
        <CardBody>
          <div className="flex flex-col items-center gap-2 py-10 text-center">
            <ShieldAlert size={20} className="text-warn" aria-hidden="true" />
            <p className="text-sm font-medium text-fg">Administrator access required</p>
            <p className="text-xs text-fg-muted">Only platform administrators can change the platform settings.</p>
          </div>
        </CardBody>
      </Card>
    );
  }

  const open = settings?.allow_self_registration ?? false;

  return (
    <div className="space-y-4 pb-16">
      <div>
        <h1 className="text-xl font-semibold text-fg">Platform settings</h1>
        <p className="mt-1 text-sm text-fg-muted">Settings for everyone on this NetLab Academy. Changes are saved straight away.</p>
      </div>

      {error && (
        <div role="alert" className="rounded-md border border-danger/25 bg-danger/10 px-3 py-2.5 text-sm text-danger">
          {error}
        </div>
      )}

      <Card>
        <CardHeader>
          <h2 className="flex items-center gap-1.5 text-sm font-semibold text-fg">
            <UserPlus size={14} className="text-fg-muted" aria-hidden="true" /> Accounts
          </h2>
        </CardHeader>
        <CardBody>
          {!settings ? (
            <p className="text-sm text-fg-muted">{error ? "—" : "Loading…"}</p>
          ) : (
            <div className="space-y-3">
              <div className="flex items-start gap-4">
                <div className="min-w-0 flex-1">
                  <p id="self-registration-label" className="text-sm font-medium text-fg">Allow self-registration</p>
                  <p id="self-registration-help" className="mt-0.5 text-xs text-fg-muted">
                    Anyone can create a student account on the sign-up page. Turn it off to add people yourself
                    (Add user, CSV import, invitations); the sign-up page and its links are then closed. Existing
                    accounts are not affected.
                  </p>
                </div>
                <button type="button" role="switch" aria-checked={open} disabled={saving}
                  aria-labelledby="self-registration-label" aria-describedby="self-registration-help"
                  onClick={() => void setRegistration(!open)}
                  className={"relative mt-0.5 inline-flex h-5 w-9 shrink-0 items-center rounded-full border transition-colors " +
                    "disabled:cursor-not-allowed disabled:opacity-60 " +
                    (open ? "border-accent bg-accent" : "border-line bg-overlay")}>
                  <span aria-hidden="true"
                    className={"inline-block h-3.5 w-3.5 rounded-full bg-white shadow transition-transform " +
                      (open ? "translate-x-[18px]" : "translate-x-[2px]")} />
                </button>
              </div>
              <p className="text-xs">
                <span className={"rounded-full border px-2 py-0.5 font-medium " +
                  (open ? "border-ok/25 bg-ok/10 text-ok" : "border-warn/25 bg-warn/10 text-warn")}>
                  {open ? "Open: anyone can sign up" : "Closed: by invitation only"}
                </span>
              </p>
              {saved && <p role="status" className="text-sm text-ok">{saved}</p>}
              {settings.updated_at && (
                <p className="text-xs text-fg-muted">
                  Last changed {new Date(settings.updated_at).toLocaleString()}
                  {settings.updated_by ? ` by ${settings.updated_by}` : ""}
                </p>
              )}
            </div>
          )}
        </CardBody>
      </Card>
    </div>
  );
}
