import { Suspense } from "react";

import { redirect } from "next/navigation";

import { DashboardShell } from "@/components/layout/dashboard-shell";
import { Skeleton } from "@/components/ui/skeleton";
import { getCurrentUserServer } from "@/lib/auth";
import { AuthProvider } from "@/providers/auth-provider";

/**
 * Validates the session against the backend (GET /auth/me) before
 * rendering any dashboard page. Runs inside a Suspense boundary so the
 * static shell can stream while the session check completes.
 */
async function ProtectedShell({ children }: { children: React.ReactNode }) {
  const user = await getCurrentUserServer();
  if (!user) {
    redirect("/login?reason=expired");
  }

  return (
    <AuthProvider initialUser={user}>
      <DashboardShell user={user}>
        {/* Inner boundary below the shared layout: on client navigations
            only this region re-renders, so it (not the outer boundary)
            is what defers query components that read the clock during
            SSR (TanStack Query) instead of blocking prerender. */}
        <Suspense fallback={<PageContentFallback />}>{children}</Suspense>
      </DashboardShell>
    </AuthProvider>
  );
}

/** Content-column skeleton shown while a page streams in. */
function PageContentFallback() {
  return (
    <div className="space-y-4" aria-label="Loading page">
      <Skeleton className="h-9 w-72 max-w-full" />
      <Skeleton className="h-56 w-full" />
      <Skeleton className="h-32 w-full" />
    </div>
  );
}

function DashboardFallback() {
  return (
    <div className="min-h-dvh">
      <div className="flex h-16 items-center gap-3 border-b px-4 sm:px-6">
        <Skeleton className="h-9 w-9 rounded-xl" />
        <Skeleton className="h-5 w-32" />
        <div className="ml-6 hidden gap-2 md:flex">
          <Skeleton className="h-8 w-24 rounded-full" />
          <Skeleton className="h-8 w-28 rounded-full" />
          <Skeleton className="h-8 w-24 rounded-full" />
        </div>
        <Skeleton className="ml-auto h-9 w-9 rounded-full" />
      </div>
      <div className="mx-auto w-full max-w-6xl px-4 py-10 sm:px-6">
        <Skeleton className="h-10 w-72 max-w-full" />
        <Skeleton className="mt-3 h-5 w-96 max-w-full" />
        <Skeleton className="mt-8 h-14 w-full rounded-full" />
        <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
          <Skeleton className="h-44 w-full rounded-3xl" />
          <Skeleton className="h-44 w-full rounded-3xl" />
          <Skeleton className="h-44 w-full rounded-3xl" />
        </div>
      </div>
    </div>
  );
}

export default function DashboardLayout(props: LayoutProps<"/dashboard">) {
  return (
    <Suspense fallback={<DashboardFallback />}>
      <ProtectedShell>{props.children}</ProtectedShell>
    </Suspense>
  );
}
