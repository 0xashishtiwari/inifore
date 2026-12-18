import { Suspense } from "react";

import type { Metadata } from "next";

import { FolderGit2 } from "lucide-react";

import { RepositoriesBrowser } from "@/components/repositories/repositories-browser";
import { PageHeader } from "@/components/shared/page-header";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Repositories" };

function firstParam(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

async function RepositoriesContent(props: PageProps<"/dashboard/repositories">) {
  const searchParams = await props.searchParams;
  const justConnected = firstParam(searchParams.github) === "connected";
  const initialQuery = firstParam(searchParams.q) ?? "";

  return (
    <RepositoriesBrowser justConnected={justConnected} initialQuery={initialQuery} />
  );
}

export default function RepositoriesPage(props: PageProps<"/dashboard/repositories">) {
  return (
    <div className="space-y-6">
      <PageHeader
        title="Repositories"
        eyebrow="Your code"
        icon={<FolderGit2 className="size-3.5" aria-hidden />}
        eyebrowClassName="bg-sky-100 text-sky-700 dark:bg-sky-500/15 dark:text-sky-300"
        description="Repositories granted to your GitHub App installations. Opening this page refreshes metadata from GitHub (sync-on-read)."
      />
      <Suspense
        fallback={
          <div className="space-y-2" aria-label="Loading repositories">
            <Skeleton className="h-10 w-full" />
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
            <Skeleton className="h-12 w-full" />
          </div>
        }
      >
        <RepositoriesContent {...props} />
      </Suspense>
    </div>
  );
}
