import type { Metadata } from "next";
import { DashboardOverview } from "./DashboardOverview";

export const metadata: Metadata = { title: "Dashboard" };

export default function DashboardPage() {
  return (
    <div className="mx-auto max-w-5xl space-y-6">
      <div>
        <h1 className="text-xl font-semibold text-fg">Overview</h1>
        <p className="mt-1 text-sm text-fg-muted">What needs your attention next.</p>
      </div>
      <DashboardOverview />
    </div>
  );
}
