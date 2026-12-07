import type { Metadata } from "next";
import { PlatformSettingsAdmin } from "@/components/admin/PlatformSettingsAdmin";

export const metadata: Metadata = { title: "Platform settings" };

export default function PlatformSettingsPage() {
  return (
    <div className="max-w-3xl mx-auto">
      <PlatformSettingsAdmin />
    </div>
  );
}
