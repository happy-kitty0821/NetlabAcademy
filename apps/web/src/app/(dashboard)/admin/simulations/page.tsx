import type { Metadata } from "next";
import { LiveSimulations } from "@/components/admin/LiveSimulations";

export const metadata: Metadata = { title: "Live labs" };

export default function AdminSimulationsPage() {
  return (
    <div className="max-w-6xl mx-auto">
      <LiveSimulations />
    </div>
  );
}
