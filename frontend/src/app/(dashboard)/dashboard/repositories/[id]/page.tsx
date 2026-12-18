import { Suspense } from "react";

import type { Metadata } from "next";

import { RepositoryDetail } from "@/components/repositories/repository-detail";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Repository" };

function RepositoryDetailFallback() {
  return (
    <div className="space-y-4" aria-label="Loading repository">
      <Skeleton className="h-4 w-40" />
      <Skeleton className="h-9 w-72 max-w-full" />
      <Skeleton className="h-56 w-full" />
      <Skeleton className="h-32 w-full" />
    </div>
  );
}

export default function RepositoryDetailPage(
  props: PageProps<"/dashboard/repositories/[id]">,
) {
  // Resolve `params` inside the boundary (Cache Components pattern):
  // awaiting params at the top level would suspend outside any
  // boundary on client navigations, and the query-driven detail
  // tree below reads the clock during SSR (TanStack Query), which
  // must defer to this boundary instead of blocking prerender.
  return (
    <Suspense fallback={<RepositoryDetailFallback />}>
      {props.params.then(({ id }) => (
        <RepositoryDetail id={id} />
      ))}
    </Suspense>
  );
}
