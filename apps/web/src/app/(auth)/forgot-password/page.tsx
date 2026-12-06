import type { Metadata } from "next";
import Link from "next/link";
import { AuthShell } from "@/components/auth/AuthShell";
import { ForgotPasswordForm } from "@/components/auth/ForgotPasswordForm";

export const metadata: Metadata = { title: "Forgot password" };

export default function ForgotPasswordPage() {
  return (
    <AuthShell
      title="Forgot your password?"
      subtitle="Enter the email you sign in with and we'll send you a link to choose a new one."
      footer={<>Remembered it? <Link href="/login" className="font-medium text-accent hover:underline">Sign in</Link></>}
    >
      <ForgotPasswordForm />
    </AuthShell>
  );
}
