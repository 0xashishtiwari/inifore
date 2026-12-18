import { Suspense } from "react";

import type { Metadata } from "next";

import { GlobalMonitoring } from "@/components/monitoring/global-monitoring";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "API monitoring" };

function MonitoringFallback() {
  return (
    <div className="space-y-4" aria-label="Loading monitoring">
      <Skeleton className="h-9 w-72 max-w-full" />
      <Skeleton className="h-32 w-full" />
      <Skeleton className="h-56 w-full" />
    </div>
  );
}

export default function MonitoringPage() {
  return (
    <Suspense fallback={<MonitoringFallback />}>
      <GlobalMonitoring />
    </Suspense>
  );
}
