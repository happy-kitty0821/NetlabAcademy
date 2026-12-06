import type { Metadata } from "next";
import { EmailAdmin } from "@/components/admin/EmailAdmin";

export const metadata: Metadata = { title: "Email" };

export default function EmailPage() {
  return (
    <div className="max-w-5xl mx-auto">
      <EmailAdmin />
    </div>
  );
}
