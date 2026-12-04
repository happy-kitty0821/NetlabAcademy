import type { Metadata } from "next";
import { AssignmentDetail } from "@/components/courses/assignments/AssignmentDetail";

export const metadata: Metadata = { title: "Assignment" };

export default function AssignmentPage() {
  return <AssignmentDetail />;
}
