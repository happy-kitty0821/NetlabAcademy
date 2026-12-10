import type { Metadata } from "next";
import { ExamAttempt } from "@/components/exams/ExamAttempt";

export const metadata: Metadata = { title: "Exam" };

export default function ExamAttemptPage() {
  return <ExamAttempt />;
}
