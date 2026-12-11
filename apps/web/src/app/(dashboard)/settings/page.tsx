import type { Metadata } from "next";
import { AccountSettings } from "@/components/settings/AccountSettings";

export const metadata: Metadata = { title: "Settings" };

export default function SettingsPage() {
  return (
    <div className="max-w-3xl mx-auto space-y-5">
      <div>
        <h1 className="text-xl font-semibold text-fg">Settings</h1>
        <p className="mt-1 text-sm text-fg-muted">Your profile, password and lab workspace.</p>
      </div>
      <AccountSettings />
    </div>
  );
}
