import { Suspense } from "react";
import type { Metadata } from "next";
import { QuestionBank } from "@/components/exams/QuestionBank";

export const metadata: Metadata = { title: "Question bank" };

export default function QuestionBankPage() {
  // It reads ?question=<id>.
  return <Suspense><QuestionBank /></Suspense>;
}
