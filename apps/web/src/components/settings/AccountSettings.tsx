"use client";

/**
 * Settings page body: the signed-in user's profile (names, time zone, bio)
 * and their password.  Each card saves on its own.
 */

import { useMemo, useState, type FormEvent } from "react";
import { Check, KeyRound, UserRound } from "lucide-react";
import { Badge } from "@/components/ui/Badge";
import { Button } from "@/components/ui/Button";
import { Card, CardBody, CardHeader } from "@/components/ui/Card";
import { Input } from "@/components/ui/Input";
import { useAuth } from "@/lib/auth-context";
import { errorText, fieldErrors } from "@/lib/users-api";
import type { User } from "@/types/api";

const LABEL = "text-xs font-medium text-fg-muted uppercase tracking-wide";
const FIELD =
  "w-full px-3 py-2 text-sm rounded-md bg-overlay text-fg border border-line " +
  "focus:outline-none focus:border-accent focus:ring-1 focus:ring-accent";
const BIO_MAX = 500;

/** IANA time zones the browser knows, with the current one always included. */
function timeZones(current: string): string[] {
  const known = typeof Intl.supportedValuesOf === "function" ? Intl.supportedValuesOf("timeZone") : [];
  return [...new Set(["UTC", current, ...known])].sort((a, b) =>
    a === "UTC" ? -1 : b === "UTC" ? 1 : a.localeCompare(b));
}

function browserTimeZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}

function Saved({ show }: { show: boolean }) {
  if (!show) return null;
  return (
    <span role="status" className="inline-flex items-center gap-1 text-xs text-ok">
      <Check size={13} aria-hidden="true" /> Saved
    </span>
  );
}

function Alert({ message }: { message: string | null }) {
  if (!message) return null;
  return (
    <div role="alert" className="rounded-md border border-danger/25 bg-danger/10 px-3 py-2.5 text-sm text-danger">
      {message}
    </div>
  );
}

function ProfileCard({ user }: { user: User }) {
  const { updateProfile } = useAuth();
  const initial = useMemo(() => ({
    first_name: user.first_name,
    last_name: user.last_name,
    timezone: user.profile?.timezone ?? "UTC",
    bio: user.profile?.bio ?? "",
  }), [user]);
  const [form, setForm] = useState(initial);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const zones = useMemo(() => timeZones(form.timezone), [form.timezone]);
  const detected = useMemo(browserTimeZone, []);

  const changed = (Object.keys(form) as (keyof typeof form)[]).filter((k) => form[k] !== initial[k]);

  function set<K extends keyof typeof form>(field: K, value: string) {
    setForm((f) => ({ ...f, [field]: value }));
    setErrors((e) => ({ ...e, [field]: "" }));
    setSaved(false);
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (!changed.length) return;
    setSaving(true);
    setFailure(null);
    setErrors({});
    try {
      const trimmed = { ...form, first_name: form.first_name.trim(), last_name: form.last_name.trim(), bio: form.bio.trim() };
      setForm(trimmed);
      await updateProfile(Object.fromEntries(changed.map((k) => [k, trimmed[k]])));
      setSaved(true);
    } catch (err) {
      const fields = fieldErrors(err);
      if (Object.keys(fields).length) setErrors(fields);
      else setFailure(errorText(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card as="section">
      <CardHeader className="flex items-center gap-2">
        <UserRound size={15} className="text-accent" aria-hidden="true" />
        <h2 className="text-sm font-semibold text-fg">Profile</h2>
      </CardHeader>
      <CardBody>
        <form onSubmit={submit} noValidate className="flex flex-col gap-4">
          <Alert message={failure} />
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Input label="First name" id="first_name" autoComplete="given-name" required
              value={form.first_name} onChange={(e) => set("first_name", e.target.value)}
              error={errors.first_name} />
            <Input label="Last name" id="last_name" autoComplete="family-name" required
              value={form.last_name} onChange={(e) => set("last_name", e.target.value)}
              error={errors.last_name} />
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Input label="Email" id="email" value={user.email} readOnly disabled
              hint="Ask an administrator to change your email." />
            <div className="flex flex-col gap-1">
              <span className={LABEL}>Role</span>
              <div className="flex items-center gap-2 py-2">
                <Badge variant={user.role}>{user.role}</Badge>
                <span className="text-xs text-fg-subtle">
                  Member since {new Date(user.date_joined).toLocaleDateString(undefined, { dateStyle: "medium" })}
                </span>
              </div>
            </div>
          </div>

          <div className="flex flex-col gap-1">
            <label htmlFor="timezone" className={LABEL}>Time zone</label>
            <div className="flex gap-2">
              <select id="timezone" value={form.timezone} onChange={(e) => set("timezone", e.target.value)}
                className={FIELD} aria-invalid={errors.timezone ? "true" : undefined}>
                {zones.map((z) => <option key={z} value={z}>{z.replace(/_/g, " ")}</option>)}
              </select>
              {detected !== form.timezone && (
                <Button type="button" variant="secondary" size="sm" className="shrink-0"
                  onClick={() => set("timezone", detected)}>
                  Use {detected.replace(/_/g, " ")}
                </Button>
              )}
            </div>
            {errors.timezone && <p role="alert" className="text-xs text-danger">{errors.timezone}</p>}
          </div>

          <div className="flex flex-col gap-1">
            <label htmlFor="bio" className={LABEL}>About you</label>
            <textarea id="bio" rows={3} maxLength={BIO_MAX} value={form.bio}
              onChange={(e) => set("bio", e.target.value)}
              placeholder="e.g. Studying for the CCNA."
              className={FIELD + " resize-y"} aria-invalid={errors.bio ? "true" : undefined} />
            <p className={"text-xs " + (errors.bio ? "text-danger" : "text-fg-subtle")}>
              {errors.bio || `${form.bio.length}/${BIO_MAX}`}
            </p>
          </div>

          <div className="flex items-center justify-end gap-3">
            <Saved show={saved && !changed.length} />
            <Button type="submit" loading={saving} disabled={!changed.length}>Save profile</Button>
          </div>
        </form>
      </CardBody>
    </Card>
  );
}

const EMPTY_PASSWORDS = { current_password: "", new_password: "", confirm: "" };

function PasswordCard() {
  const { changePassword } = useAuth();
  const [form, setForm] = useState(EMPTY_PASSWORDS);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [failure, setFailure] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);

  function set(field: keyof typeof form, value: string) {
    setForm((f) => ({ ...f, [field]: value }));
    setErrors((e) => ({ ...e, [field]: "" }));
    setSaved(false);
  }

  async function submit(e: FormEvent) {
    e.preventDefault();
    const missing: Record<string, string> = {};
    if (!form.current_password) missing.current_password = "Enter your current password.";
    if (!form.new_password) missing.new_password = "Enter a new password.";
    if (form.new_password && form.confirm !== form.new_password) missing.confirm = "Passwords do not match.";
    if (Object.keys(missing).length) {
      setErrors(missing);
      return;
    }
    setSaving(true);
    setFailure(null);
    setErrors({});
    try {
      await changePassword(form.current_password, form.new_password);
      setForm(EMPTY_PASSWORDS);
      setSaved(true);
    } catch (err) {
      const fields = fieldErrors(err);
      if (Object.keys(fields).length) setErrors(fields);
      else setFailure(errorText(err));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Card as="section">
      <CardHeader className="flex items-center gap-2">
        <KeyRound size={15} className="text-accent" aria-hidden="true" />
        <h2 className="text-sm font-semibold text-fg">Password</h2>
      </CardHeader>
      <CardBody>
        <form onSubmit={submit} noValidate className="flex flex-col gap-4">
          <Alert message={failure} />
          <Input label="Current password" id="current_password" type="password"
            autoComplete="current-password" value={form.current_password}
            onChange={(e) => set("current_password", e.target.value)} error={errors.current_password} />
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <Input label="New password" id="new_password" type="password" autoComplete="new-password"
              value={form.new_password} onChange={(e) => set("new_password", e.target.value)}
              error={errors.new_password} hint="Minimum 8 characters." />
            <Input label="Confirm new password" id="confirm_password" type="password"
              autoComplete="new-password" value={form.confirm}
              onChange={(e) => set("confirm", e.target.value)} error={errors.confirm} />
          </div>
          <div className="flex items-center justify-between gap-3">
            <p className="text-xs text-fg-subtle">Changing your password signs you out everywhere else.</p>
            <div className="flex items-center gap-3">
              <Saved show={saved} />
              <Button type="submit" loading={saving}>Change password</Button>
            </div>
          </div>
        </form>
      </CardBody>
    </Card>
  );
}

export function AccountSettings() {
  const { user } = useAuth();
  if (!user) return null;
  return (
    <div className="space-y-5">
      <ProfileCard user={user} />
      <PasswordCard />
    </div>
  );
}
