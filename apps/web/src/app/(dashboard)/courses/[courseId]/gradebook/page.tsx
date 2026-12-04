import type { Metadata } from "next";
import { Gradebook } from "@/components/courses/Gradebook";

export const metadata: Metadata = { title: "Gradebook" };

export default function GradebookPage() {
  return <Gradebook />;
}
