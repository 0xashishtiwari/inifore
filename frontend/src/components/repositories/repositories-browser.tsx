"use client";

import { useMemo, useState } from "react";

import Link from "next/link";

import { motion } from "motion/react";
import { ChevronLeft, ChevronRight, CircleCheck, FolderGit2, Plug, RefreshCw, Search } from "lucide-react";

import { EmptyState } from "@/components/shared/empty-state";
import { Reveal } from "@/components/shared/reveal";
import { ErrorAlert } from "@/components/shared/error-alert";
import { RepositoryCard } from "@/components/repositories/repository-card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useRepositories } from "@/hooks/use-repositories";
import { ApiError } from "@/lib/api-client";
import { cn } from "@/lib/utils";

type VisibilityFilter = "all" | "public" | "private";

const PER_PAGE = 24;

const FILTERS: Array<{ value: VisibilityFilter; label: string }> = [
  { value: "all", label: "All" },
  { value: "public", label: "Public" },
  { value: "private", label: "Private" },
];

export function RepositoriesBrowser({
  justConnected = false,
  initialQuery = "",
}: {
  justConnected?: boolean;
  initialQuery?: string;
}) {
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState(initialQuery);
  const [visibility, setVisibility] = useState<VisibilityFilter>("all");

  const repositoriesQuery = useRepositories({ page, perPage: PER_PAGE });
  const data = repositoriesQuery.data;

  const visibleRepositories = useMemo(() => {
    if (!data) return [];
    const term = search.trim().toLowerCase();
    return data.items.filter((repository) => {
      if (visibility === "public" && repository.is_private) return false;
      if (visibility === "private" && !repository.is_private) return false;
      if (!term) return true;
      return (
        repository.full_name.toLowerCase().includes(term) ||
        repository.name.toLowerCase().includes(term) ||
        (repository.owner_login ?? "").toLowerCase().includes(term) ||
        (repository.description ?? "").toLowerCase().includes(term)
      );
    });
  }, [data, search, visibility]);

  const error = repositoriesQuery.error;
  const isGitHubNotConfigured = error instanceof ApiError && error.status === 503;

  return (
    <div className="space-y-6">
      {justConnected ? (
        <div
          role="status"
          className="flex items-start gap-3 rounded-3xl bg-gradient-to-r from-emerald-50 via-sky-50 to-violet-50 px-5 py-4 text-sm text-foreground ring-1 ring-emerald-200/70 dark:from-emerald-500/10 dark:via-sky-500/10 dark:to-violet-500/10 dark:ring-emerald-500/20"
        >
          <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-emerald-500 text-white shadow-md shadow-emerald-500/30">
            <CircleCheck className="size-4" aria-hidden />
          </span>
          <span>
            GitHub connected — the installation was recorded. Repositories
            granted to the app are synchronized below; if the list is still
            empty, click “Sync from GitHub”.
          </span>
        </div>
      ) : null}

      <div className="flex flex-wrap items-center gap-3">
        <div className="relative min-w-52 flex-1 sm:max-w-sm">
          <Search
            className="pointer-events-none absolute top-1/2 left-4 size-4.5 -translate-y-1/2 text-muted-foreground"
            aria-hidden
          />
          <Input
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search repositories on this page…"
            aria-label="Search repositories on this page"
            className="h-11 rounded-full bg-card pr-4 pl-11 shadow-sm ring-1 ring-border transition-shadow focus-visible:border-violet-300 focus-visible:ring-2 focus-visible:ring-violet-400/50"
          />
        </div>

        <div
          className="inline-flex items-center rounded-full bg-muted p-1"
          role="group"
          aria-label="Filter by visibility"
        >
          {FILTERS.map((filter) => {
            const active = visibility === filter.value;
            return (
              <button
                key={filter.value}
                type="button"
                onClick={() => setVisibility(filter.value)}
                aria-pressed={active}
                className={cn(
                  "relative cursor-pointer rounded-full px-4 py-1.5 text-sm font-medium transition-colors",
                  active
                    ? "text-white"
                    : "text-muted-foreground hover:text-foreground",
                )}
              >
                {active ? (
                  <motion.span
                    layoutId="repo-filter-pill"
                    transition={{ type: "spring", stiffness: 420, damping: 34 }}
                    className="absolute inset-0 rounded-full bg-gradient-to-r from-violet-600 to-pink-500 shadow-md shadow-pink-500/30"
                    aria-hidden
                  />
                ) : null}
                <span className="relative z-10">{filter.label}</span>
              </button>
            );
          })}
        </div>

        <Button
          type="button"
          variant="outline"
          className="ml-auto bg-card"
          onClick={() => repositoriesQuery.refetch()}
          disabled={repositoriesQuery.isFetching}
        >
          <RefreshCw
            className={cn(repositoriesQuery.isFetching && "animate-spin")}
            aria-hidden
          />
          Sync from GitHub
        </Button>
      </div>

      {error instanceof ApiError ? (
        <ErrorAlert
          title={isGitHubNotConfigured ? "GitHub is not configured" : "Could not load repositories"}
          message={
            isGitHubNotConfigured
              ? "The GitHub App is not configured on the server, so repositories cannot be synchronized yet."
              : error.message
          }
        />
      ) : null}

      {repositoriesQuery.isPending ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-label="Loading repositories">
          {Array.from({ length: 6 }).map((_, i) => (
            <Skeleton key={i} className="h-44 w-full rounded-3xl" />
          ))}
        </div>
      ) : data && data.items.length === 0 ? (
        <EmptyState
          icon={FolderGit2}
          title={error ? "No repositories loaded" : "No repositories synchronized yet"}
          description={
            error
              ? "Fix the problem above and try syncing again."
              : "Connect the GitHub App and grant access to at least one repository, then sync — granted repositories will appear here."
          }
        >
          {!error ? (
            <Button render={<Link href="/dashboard/integrations" />}>
              <Plug aria-hidden />
              Connect GitHub
            </Button>
          ) : (
            <Button type="button" variant="outline" onClick={() => repositoriesQuery.refetch()}>
              <RefreshCw aria-hidden />
              Retry sync
            </Button>
          )}
        </EmptyState>
      ) : data && visibleRepositories.length === 0 ? (
        <EmptyState
          icon={Search}
          title="No repositories match your filters"
          description="Try a different search term or visibility filter. Filtering applies to the repositories loaded on the current page."
        >
          <Button
            type="button"
            variant="outline"
            onClick={() => {
              setSearch("");
              setVisibility("all");
            }}
          >
            Clear filters
          </Button>
        </EmptyState>
      ) : data ? (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {visibleRepositories.map((repository, index) => (
              <Reveal key={repository.id} delay={(index % 9) * 55} className="h-full">
                <RepositoryCard repository={repository} />
              </Reveal>
            ))}
          </div>
          <p className="text-xs text-muted-foreground">
            Showing {visibleRepositories.length} of {data.items.length} repositories on this
            page · {data.total} total · page {data.page} of {data.total_pages || 1}
          </p>
        </>
      ) : null}

      {data && data.total_pages > 1 ? (
        <nav className="flex items-center justify-center gap-3" aria-label="Repository pages">
          <Button
            type="button"
            variant="outline"
            className="bg-card"
            disabled={page <= 1 || repositoriesQuery.isFetching}
            onClick={() => setPage((current) => Math.max(1, current - 1))}
          >
            <ChevronLeft aria-hidden />
            Previous
          </Button>
          <span className="text-sm text-muted-foreground">
            Page {data.page} of {data.total_pages}
          </span>
          <Button
            type="button"
            variant="outline"
            className="bg-card"
            disabled={page >= data.total_pages || repositoriesQuery.isFetching}
            onClick={() => setPage((current) => current + 1)}
          >
            Next
            <ChevronRight aria-hidden />
          </Button>
        </nav>
      ) : null}
    </div>
  );
}
