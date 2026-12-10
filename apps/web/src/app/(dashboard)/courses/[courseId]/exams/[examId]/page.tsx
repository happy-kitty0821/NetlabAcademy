import type { Metadata } from "next";
import { ExamDetail } from "@/components/exams/ExamDetail";

export const metadata: Metadata = { title: "Exam" };

export default function ExamDetailPage() {
  return <ExamDetail />;
}
