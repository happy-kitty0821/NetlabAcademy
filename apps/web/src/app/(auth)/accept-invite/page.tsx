import { Suspense } from "react";
import type { Metadata } from "next";
import { AuthShell } from "@/components/auth/AuthShell";
import { SetPasswordForm } from "@/components/auth/SetPasswordForm";

export const metadata: Metadata = { title: "Accept invitation" };

export default function AcceptInvitePage() {
  return (
    <AuthShell title="Set up your account" subtitle="Choose a password to activate your NetLab Academy account.">
      <Suspense fallback={null}>
        <SetPasswordForm purpose="invite" />
      </Suspense>
    </AuthShell>
  );
}
