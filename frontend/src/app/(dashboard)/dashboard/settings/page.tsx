import type { Metadata } from "next";

import { Settings2 } from "lucide-react";

import { AccountSettings } from "@/components/dashboard/account-settings";
import { PageHeader } from "@/components/shared/page-header";

export const metadata: Metadata = { title: "Settings" };

export default function SettingsPage() {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Settings"
        eyebrow="Account"
        icon={<Settings2 className="size-3.5" aria-hidden />}
        eyebrowClassName="bg-amber-100 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300"
        description="Your account, session, and GitHub connection. Only options supported by the backend are shown."
      />
      <AccountSettings />
    </div>
  );
}
