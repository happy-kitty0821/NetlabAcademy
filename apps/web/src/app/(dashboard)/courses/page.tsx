import type { Metadata } from "next";
import { CoursesHome } from "@/components/courses/CoursesHome";

export const metadata: Metadata = { title: "Courses" };

export default function CoursesPage() {
  return <CoursesHome />;
}
