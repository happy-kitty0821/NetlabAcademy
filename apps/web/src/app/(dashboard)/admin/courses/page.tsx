import type { Metadata } from "next";
import { CoursesAdmin } from "@/components/admin/CoursesAdmin";

export const metadata: Metadata = { title: "Course Management" };

export default function AdminCoursesPage() {
  return (
    <div className="max-w-6xl mx-auto">
      <CoursesAdmin />
    </div>
  );
}
