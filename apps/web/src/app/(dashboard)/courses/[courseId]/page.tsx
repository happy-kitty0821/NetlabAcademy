import type { Metadata } from "next";
import { CourseDetail } from "@/components/courses/CourseDetail";

export const metadata: Metadata = { title: "Course" };

export default function CoursePage() {
  return <CourseDetail />;
}
