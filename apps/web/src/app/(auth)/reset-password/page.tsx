import { Suspense } from "react";
import type { Metadata } from "next";
import Link from "next/link";
import { AuthShell } from "@/components/auth/AuthShell";
import { SetPasswordForm } from "@/components/auth/SetPasswordForm";

export const metadata: Metadata = { title: "Reset password" };

export default function ResetPasswordPage() {
  return (
    <AuthShell
      title="Choose a new password"
      subtitle="You'll be signed out everywhere else once it's saved."
      footer={<Link href="/login" className="font-medium text-accent hover:underline">Back to sign in</Link>}
    >
      <Suspense fallback={null}>
        <SetPasswordForm purpose="password_reset" />
      </Suspense>
    </AuthShell>
  );
}
