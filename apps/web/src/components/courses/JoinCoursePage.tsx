"use client";

/**
 * /courses/join?code=… — where a course invite link lands.  The code is
 * filled in; the student checks it and joins.
 */

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft, KeyRound } from "lucide-react";
import { useAuth } from "@/lib/auth-context";
import { formatJoinCode } from "@/lib/courses-api";
import { JoinCourseForm } from "./CourseDialogs";

export function JoinCoursePage() {
  const params = useSearchParams();
  const router = useRouter();
  const { user } = useAuth();
  const code = (params.get("code") ?? "").replace(/[^a-z0-9]/gi, "").toUpperCase().slice(0, 8);

  return (
    <div className="mx-auto max-w-sm space-y-4 py-6">
      <Link href="/courses" className="inline-flex items-center gap-1 text-xs text-fg-muted hover:text-fg">
        <ArrowLeft size={13} aria-hidden="true" /> Courses
      </Link>
      <div className="confirm-panel space-y-4 rounded-xl border border-line bg-panel p-5 shadow-sm">
        <div className="flex flex-col items-center gap-2 text-center">
          <div className="flex h-11 w-11 items-center justify-center rounded-xl bg-accent-subtle" aria-hidden="true">
            <KeyRound size={18} className="text-accent" />
          </div>
          <h1 className="text-lg font-semibold text-fg">Join a course</h1>
          <p className="text-xs text-fg-muted">
            {code ? "You've been invited to a course. Check the code and join." : "Enter the code your instructor gave you."}
          </p>
        </div>
        {user && user.role !== "student" ? (
          <p role="status" className="rounded-md bg-overlay px-3 py-2 text-center text-xs text-fg-muted">
            Only student accounts join courses with a code. You&apos;re signed in as {user.role === "admin" ? "an administrator" : "an instructor"}.
          </p>
        ) : (
          <JoinCourseForm initialCode={code ? formatJoinCode(code) : ""} autoFocus={!code}
            onJoined={(course) => router.replace(`/courses/${course.id}`)} />
        )}
      </div>
    </div>
  );
}
