import type { Metadata } from "next";
import { Suspense } from "react";
import { JoinCoursePage } from "@/components/courses/JoinCoursePage";

export const metadata: Metadata = { title: "Join a course" };

export default function JoinPage() {
  return (
    <Suspense>
      <JoinCoursePage />
    </Suspense>
  );
}
