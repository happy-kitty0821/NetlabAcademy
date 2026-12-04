"use client";

/**
 * Authenticated route group layout.
 *
 * Uses the auth context to pass the real user to the DashboardShell and
 * wraps all child pages in AuthGuard so unauthenticated visitors are
 * redirected to /login.
 */

import { useRouter, usePathname } from "next/navigation";
import { DashboardShell } from "@/components/layout/DashboardShell";
import { AuthGuard } from "@/components/auth/AuthGuard";
import { ConfirmProvider } from "@/components/ui/ConfirmDialog";
import { useAuth } from "@/lib/auth-context";

// Map pathname -> page title shown in the TopBar.
const TITLES: Record<string, string> = {
  "/dashboard": "Overview",
  "/courses": "Courses",
  "/labs": "Labs",
  "/topology": "Topology Editor",
  "/admin/users": "User Management",
  "/admin/courses": "Course Management",
  "/courses/join": "Join a course",
  "/settings": "Settings",
};

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  const { user, logout } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const title = TITLES[pathname] ?? (pathname.startsWith("/courses/") ? "Courses" : "");
  const isWorkspace = pathname === "/labs/workspace" || pathname.startsWith("/labs/workspace");

  function handleLogout() {
    logout();
    router.replace("/login");
  }

  return (
    <AuthGuard>
      <ConfirmProvider>
        <DashboardShell
          user={user}
          title={isWorkspace ? "" : title}
          onLogout={handleLogout}
          fullscreen={isWorkspace}
        >
          {children}
        </DashboardShell>
      </ConfirmProvider>
    </AuthGuard>
  );
}
