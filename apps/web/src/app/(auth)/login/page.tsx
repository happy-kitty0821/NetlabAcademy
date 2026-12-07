import type { Metadata } from "next";
import Link from "next/link";
import { AuthShell } from "@/components/auth/AuthShell";
import { LoginForm } from "@/components/auth/LoginForm";
import { IfRegistrationOpen } from "@/components/auth/RegistrationLinks";

export const metadata: Metadata = {
  title: "Sign in",
};

export default function LoginPage() {
  return (
    <AuthShell
      title="Sign in"
      subtitle="Welcome back. Pick up your labs, courses and exam results where you left them."
      footer={
        <IfRegistrationOpen closed="Need an account? Ask an administrator to invite you.">
          Don&apos;t have an account?{" "}
          <Link href="/register" className="font-medium text-accent hover:underline">
            Create one
          </Link>
        </IfRegistrationOpen>
      }
    >
      <LoginForm />
    </AuthShell>
  );
}
