"use client";

import Link from "next/link";

import {
  ArrowLeft,
  ExternalLink,
  FolderGit2,
  GitBranch,
  SearchX,
} from "lucide-react";

import { ApiMonitoringPanel } from "@/components/monitoring/api-monitoring-panel";
import { RepositoryVisibilityBadge } from "@/components/repositories/repository-badges";
import { RepositoryImportPanel } from "@/components/repositories/repository-import-panel";
import { RepositoryScanPanel } from "@/components/scans/repository-scan-panel";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorAlert } from "@/components/shared/error-alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useRepository } from "@/hooks/use-repository";
import { ApiError } from "@/lib/api-client";
import { formatDateTime } from "@/lib/format";
import type { GitHubRepositoryResponse } from "@/types/api";

function InfoRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1 border-b py-3 last:border-0 sm:flex-row sm:items-center sm:justify-between">
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium sm:text-right">{children}</dd>
    </div>
  );
}

export function RepositoryDetail({ id }: { id: string }) {
  const repositoryQuery = useRepository(id);
  const repository: GitHubRepositoryResponse | null | undefined =
    repositoryQuery.data;
  const error = repositoryQuery.error;

  if (repositoryQuery.isPending) {
    return (
      <div className="space-y-4" aria-label="Loading repository">
        <Skeleton className="h-4 w-40" />
        <Skeleton className="h-9 w-72 max-w-full" />
        <Skeleton className="h-56 w-full" />
        <Skeleton className="h-32 w-full" />
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <Button
        variant="outline"
        size="sm"
        className="-ml-1 bg-card"
        render={<Link href="/dashboard/repositories" />}
      >
        <ArrowLeft aria-hidden />
        All repositories
      </Button>

      {error instanceof ApiError ? (
        <ErrorAlert title="Could not load this repository" message={error.message} />
      ) : null}

      {!error && repository === null ? (
        <EmptyState
          icon={SearchX}
          title="Repository not found"
          description="This repository is not among the accessible repositories synchronized for your account. It may not have been granted to the GitHub App, or access may have been revoked."
        >
          <Button render={<Link href="/dashboard/repositories" />}>
            Back to repositories
          </Button>
        </EmptyState>
      ) : null}

      {repository ? (
        <>
          <div className="flex flex-wrap items-center gap-3.5">
            <span className="flex size-12 items-center justify-center rounded-2xl bg-gradient-to-br from-violet-600 via-pink-500 to-amber-400 text-white shadow-lg shadow-pink-500/30">
              <FolderGit2 className="size-5.5" aria-hidden />
            </span>
            <h1 className="text-2xl font-semibold tracking-tight text-balance sm:text-3xl">
              {repository.full_name}
            </h1>
            <RepositoryVisibilityBadge isPrivate={repository.is_private} />
            {repository.html_url ? (
              <a
                href={repository.html_url}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-1 text-sm font-medium text-muted-foreground hover:text-foreground"
              >
                Open on GitHub
                <ExternalLink className="size-3.5" aria-hidden />
              </a>
            ) : null}
          </div>

          {repository.description ? (
            <p className="max-w-2xl text-sm text-muted-foreground">
              {repository.description}
            </p>
          ) : null}

          <Card>
            <CardHeader>
              <CardTitle className="text-base">Repository information</CardTitle>
            </CardHeader>
            <CardContent>
              <dl>
                <InfoRow label="Owner">{repository.owner_login ?? "—"}</InfoRow>
                <InfoRow label="Name">{repository.name}</InfoRow>
                <InfoRow label="Visibility">
                  {repository.is_private ? "Private" : "Public"}
                </InfoRow>
                <InfoRow label="Default branch">
                  {repository.default_branch ? (
                    <span className="inline-flex items-center gap-1.5 font-mono text-xs">
                      <GitBranch className="size-3.5 text-muted-foreground" aria-hidden />
                      {repository.default_branch}
                    </span>
                  ) : (
                    "—"
                  )}
                </InfoRow>
                <InfoRow label="Last updated on GitHub">
                  {formatDateTime(repository.github_updated_at)}
                </InfoRow>
                <InfoRow label="GitHub repository ID">
                  <span className="font-mono text-xs">{repository.github_repo_id}</span>
                </InfoRow>
                <InfoRow label="Platform repository ID">
                  <span className="font-mono text-xs break-all">{repository.id}</span>
                </InfoRow>
              </dl>
            </CardContent>
          </Card>

          <RepositoryImportPanel repository={repository} />

          <RepositoryScanPanel repository={repository} />

          <ApiMonitoringPanel repository={repository} />

          <p className="text-xs text-muted-foreground">
            Note: the backend has no single-repository endpoint yet, so this
            page resolves the repository from your synchronized repository
            list.
          </p>
        </>
      ) : null}
    </div>
  );
}
