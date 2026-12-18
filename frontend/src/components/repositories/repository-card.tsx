import Link from "next/link";

import { ArrowUpRight, ExternalLink, FolderGit2, GitBranch, ScanSearch } from "lucide-react";

import { RepositoryVisibilityBadge } from "@/components/repositories/repository-badges";
import { formatDate } from "@/lib/format";
import type { GitHubRepositoryResponse } from "@/types/api";

const TILE_PALETTE = [
  "bg-violet-100 text-violet-700 ring-violet-200 dark:bg-violet-500/15 dark:text-violet-300 dark:ring-violet-500/25",
  "bg-pink-100 text-pink-700 ring-pink-200 dark:bg-pink-500/15 dark:text-pink-300 dark:ring-pink-500/25",
  "bg-sky-100 text-sky-700 ring-sky-200 dark:bg-sky-500/15 dark:text-sky-300 dark:ring-sky-500/25",
  "bg-emerald-100 text-emerald-700 ring-emerald-200 dark:bg-emerald-500/15 dark:text-emerald-300 dark:ring-emerald-500/25",
  "bg-amber-100 text-amber-800 ring-amber-200 dark:bg-amber-500/15 dark:text-amber-300 dark:ring-amber-500/25",
] as const;

function tileClassFor(seed: string): string {
  let hash = 0;
  for (let i = 0; i < seed.length; i += 1) {
    hash = (hash * 31 + seed.charCodeAt(i)) >>> 0;
  }
  return TILE_PALETTE[hash % TILE_PALETTE.length] ?? TILE_PALETTE[0];
}

/** Mobbin-style repository card (stretched-link pattern) with a pastel tile. */
export function RepositoryCard({ repository }: { repository: GitHubRepositoryResponse }) {
  return (
    <div className="group relative h-full rounded-3xl bg-card p-5 ring-1 ring-border transition-all duration-300 hover:-translate-y-1 hover:shadow-[0_20px_44px_-16px_rgb(120_50_180/0.3)] hover:ring-violet-300/60 dark:hover:ring-violet-500/40">
      <span
        aria-hidden
        className="absolute inset-x-6 top-0 h-1 rounded-b-full bg-gradient-to-r from-violet-500 via-pink-500 to-amber-400 opacity-0 transition-opacity duration-300 group-hover:opacity-100"
      />
      <Link
        href={`/dashboard/repositories/${repository.id}`}
        aria-label={`Open ${repository.full_name}`}
        className="absolute inset-0 rounded-3xl focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
      />
      <div className="pointer-events-none relative">
        <div className="flex items-start justify-between gap-3">
          <span
            className={`flex size-11 items-center justify-center rounded-2xl ring-1 transition-transform duration-300 group-hover:scale-110 group-hover:-rotate-6 ${tileClassFor(repository.full_name)}`}
          >
            <FolderGit2 className="size-5" aria-hidden />
          </span>
          <div className="flex items-center gap-1.5">
            <RepositoryVisibilityBadge isPrivate={repository.is_private} />
            {repository.html_url ? (
              <a
                href={repository.html_url}
                target="_blank"
                rel="noopener noreferrer"
                aria-label={`Open ${repository.full_name} on GitHub`}
                className="pointer-events-auto inline-flex size-7 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                <ExternalLink className="size-3.5" aria-hidden />
              </a>
            ) : null}
          </div>
        </div>

        <p className="mt-4 truncate text-[15px] font-semibold tracking-tight">
          {repository.name}
        </p>
        <p className="truncate text-sm text-muted-foreground">
          {repository.owner_login ?? repository.full_name}
        </p>
        {repository.description ? (
          <p className="mt-2 line-clamp-2 min-h-10 text-sm text-muted-foreground">
            {repository.description}
          </p>
        ) : (
          <p className="mt-2 min-h-10 text-sm text-muted-foreground">No description</p>
        )}

        <div className="mt-3 flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5">
            <span className="inline-flex items-center gap-1.5 rounded-full bg-muted px-2.5 py-1 font-mono text-xs text-muted-foreground">
              <GitBranch className="size-3.5" aria-hidden />
              {repository.default_branch ?? "—"}
            </span>
            <a
              href={`/dashboard/repositories/${repository.id}#api-scan`}
              aria-label={`Scan ${repository.full_name} for API integrations`}
              className="pointer-events-auto inline-flex items-center gap-1 rounded-full bg-muted px-2.5 py-1 text-xs font-medium text-muted-foreground transition-colors hover:bg-pink-100 hover:text-pink-700 dark:hover:bg-pink-500/15 dark:hover:text-pink-300"
            >
              <ScanSearch className="size-3.5" aria-hidden />
              Scan APIs
            </a>
          </span>
          <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
            Updated {formatDate(repository.github_updated_at)}
            <ArrowUpRight
              className="size-3.5 transition-transform group-hover:translate-x-0.5 group-hover:-translate-y-0.5"
              aria-hidden
            />
          </span>
        </div>
      </div>
    </div>
  );
}
