"use client";

/**
 * Sign-up links that follow the platform setting: shown only while anyone
 * may create an account (an administrator can turn that off), and
 * the sign-up form, which says sign-up is closed when it is.
 */

import { Lock } from "lucide-react";
import { Button } from "@/components/ui/Button";
import { RegisterForm } from "@/components/auth/RegisterForm";
import { useRegistrationOpen } from "@/lib/platform-api";

/** *children* while self-registration is open; *closed* (default nothing) otherwise or while loading. */
export function IfRegistrationOpen({ children, closed = null }: {
  children: React.ReactNode;
  closed?: React.ReactNode;
}) {
  return <>{useRegistrationOpen() ? children : closed}</>;
}

/** The sign-up form, or a note that sign-up is closed. */
export function RegistrationGate() {
  const open = useRegistrationOpen();
  if (open === null) return <p className="py-6 text-center text-sm text-fg-muted">Loading…</p>;
  if (open) return <RegisterForm />;
  return (
    <div role="status" className="space-y-3 text-center">
      <div className="mx-auto flex h-9 w-9 items-center justify-center rounded-full bg-warn/10 text-warn">
        <Lock size={16} aria-hidden="true" />
      </div>
      <p className="text-sm font-medium text-fg">Sign-up is closed</p>
      <p className="text-sm text-fg-muted">
        Accounts on this NetLab Academy are created by its administrators. Ask one to invite you; the
        invitation email has a link to set your password.
      </p>
      <Button as="a" href="/login" variant="secondary" className="w-full justify-center">Go to sign in</Button>
    </div>
  );
}
