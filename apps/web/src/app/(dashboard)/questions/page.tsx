import type { Metadata } from "next";
import { QuestionBank } from "@/components/exams/QuestionBank";

export const metadata: Metadata = { title: "Question bank" };

export default function QuestionBankPage() {
  return <QuestionBank />;
}
