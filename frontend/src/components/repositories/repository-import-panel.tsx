"use client";

import { useEffect, useRef, useState } from "react";

import { useQueryClient } from "@tanstack/react-query";
import {
  CircleCheck,
  CircleDashed,
  CircleX,
  DownloadCloud,
  GitBranch,
  LoaderCircle,
} from "lucide-react";

import { ErrorAlert } from "@/components/shared/error-alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Skeleton } from "@/components/ui/skeleton";
import {
  latestImportQueryKey,
  useLatestRepositoryImport,
  useRepositoryImportStatus,
  useStartRepositoryImport,
} from "@/hooks/use-repository-import";
import { ApiError } from "@/lib/api-client";
import { formatBytes, formatDateTime, shortSha } from "@/lib/format";
import type {
  GitHubRepositoryResponse,
  RepositoryImportResponse,
  RepositoryImportStatus,
} from "@/types/api";

function branchValidationError(branch: string): string | null {
  const value = branch.trim();
  if (!value) return null;
  if (
    value.startsWith("-") ||
    value.startsWith("/") ||
    value.endsWith("/") ||
    value.endsWith(".lock") ||
    value.includes("..") ||
    /[\s~^:?*[\\\u0000-\u001f\u007f]/.test(value)
  ) {
    return "That doesn't look like a valid branch name.";
  }
  return null;
}

function StatusBadge({ status }: { status: RepositoryImportStatus }) {
  switch (status) {
    case "COMPLETED":
      return (
        <Badge>
          <CircleCheck aria-hidden />
          Completed
        </Badge>
      );
    case "FAILED":
      return (
        <Badge variant="destructive">
          <CircleX aria-hidden />
          Failed
        </Badge>
      );
    case "PROCESSING":
      return (
        <Badge variant="outline" className="animate-pulse">
          <LoaderCircle className="animate-spin" aria-hidden />
          Processing
        </Badge>
      );
    default:
      return (
        <Badge variant="secondary">
          <CircleDashed aria-hidden />
          Pending
        </Badge>
      );
  }
}

function ImportDetails({ job }: { job: RepositoryImportResponse }) {
  const rows: Array<{ label: string; value: React.ReactNode }> = [
    {
      label: "Branch",
      value: (
        <span className="inline-flex items-center gap-1.5 font-mono text-xs">
          <GitBranch className="size-3.5 text-muted-foreground" aria-hidden />
          {job.branch}
        </span>
      ),
    },
    {
      label: "Commit",
      value: (
        <span className="font-mono text-xs" title={job.commit_sha}>
          {shortSha(job.commit_sha)}
        </span>
      ),
    },
    {
      label: "Files / size",
      value:
        job.file_count === null
          ? "—"
          : `${job.file_count.toLocaleString()} files · ${formatBytes(job.size_bytes)}`,
    },
    {
      label: job.status === "COMPLETED" ? "Completed" : "Started",
      value: formatDateTime(job.completed_at ?? job.started_at ?? job.created_at),
    },
  ];

  return (
    <dl>
      {rows.map((row) => (
        <div
          key={row.label}
          className="flex flex-col gap-1 border-b py-2.5 last:border-0 sm:flex-row sm:items-center sm:justify-between"
        >
          <dt className="text-sm text-muted-foreground">{row.label}</dt>
          <dd className="text-sm font-medium sm:text-right">{row.value}</dd>
        </div>
      ))}
    </dl>
  );
}

interface RepositoryImportPanelProps {
  repository: GitHubRepositoryResponse;
}

export function RepositoryImportPanel({ repository }: RepositoryImportPanelProps) {
  const queryClient = useQueryClient();
  const [branchInput, setBranchInput] = useState("");
  const [branchError, setBranchError] = useState<string | null>(null);
  const [activeImportId, setActiveImportId] = useState<string | null>(null);
  const handledCompletion = useRef<string | null>(null);

  const latestQuery = useLatestRepositoryImport(repository.id);
  const statusQuery = useRepositoryImportStatus(repository.id, activeImportId);
  const startMutation = useStartRepositoryImport(repository.id);

  const trackedJob = statusQuery.data ?? null;
  const latestJob = latestQuery.data ?? null;
  const isTracking =
    activeImportId !== null &&
    (trackedJob === null ||
      trackedJob.status === "PENDING" ||
      trackedJob.status === "PROCESSING");
  const shownJob = trackedJob ?? latestJob;

  // When the tracked job completes, refresh the "latest import" view.
  useEffect(() => {
    if (
      trackedJob?.status === "COMPLETED" &&
      handledCompletion.current !== trackedJob.id
    ) {
      handledCompletion.current = trackedJob.id;
      void queryClient.invalidateQueries({
        queryKey: latestImportQueryKey(repository.id),
      });
    }
  }, [trackedJob, queryClient, repository.id]);

  const latestError =
    latestQuery.error instanceof ApiError && latestQuery.error.status !== 404
      ? latestQuery.error
      : null;
  const mutationError =
    startMutation.error instanceof ApiError ? startMutation.error : null;
  const statusError =
    statusQuery.error instanceof ApiError ? statusQuery.error : null;

  const handleStart = () => {
    const validationError = branchValidationError(branchInput);
    setBranchError(validationError);
    if (validationError) return;

    startMutation.mutate(branchInput.trim() ? branchInput.trim() : null, {
      onSuccess: (job) => {
        handledCompletion.current = null;
        setActiveImportId(job.id);
      },
    });
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2 text-base">
          <DownloadCloud className="size-4.5 text-muted-foreground" aria-hidden />
          Repository import
          {shownJob ? <StatusBadge status={shownJob.status} /> : null}
        </CardTitle>
        <p className="text-sm text-muted-foreground">
          Clone this repository into the platform at a pinned commit. The
          clone runs in the background; the source is stored server-side
          for API scanning below.
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        {latestError ? (
          <ErrorAlert
            title="Could not load import status"
            message={latestError.message}
          />
        ) : null}
        {mutationError ? (
          <ErrorAlert title="Could not start import" message={mutationError.message} />
        ) : null}
        {statusError ? (
          <ErrorAlert title="Could not refresh import status" message={statusError.message} />
        ) : null}
        {trackedJob?.status === "FAILED" && trackedJob.error_message ? (
          <ErrorAlert title="Import failed" message={trackedJob.error_message} />
        ) : null}

        {latestQuery.isPending && !shownJob ? (
          <div className="space-y-2" aria-label="Loading import status">
            <Skeleton className="h-4 w-full" />
            <Skeleton className="h-4 w-2/3" />
          </div>
        ) : shownJob ? (
          <ImportDetails job={shownJob} />
        ) : (
          <p className="text-sm text-muted-foreground">
            Not imported yet. Importing clones the branch head at an exact
            commit SHA so later analysis runs against pinned code.
          </p>
        )}

        {isTracking ? (
          <div className="space-y-2.5">
            <p className="flex items-center gap-2 text-sm text-muted-foreground" role="status">
              <LoaderCircle className="size-4 animate-spin" aria-hidden />
              {trackedJob?.status === "PROCESSING"
                ? "Cloning in progress…"
                : "Queued — waiting for the background worker to pick it up. If this stalls, make sure the Celery worker is running."}
            </p>
            <div
              className="relative h-1.5 w-full overflow-hidden rounded-full bg-muted"
              aria-hidden
            >
              <div className="import-indeterminate h-full w-1/3 rounded-full bg-primary" />
            </div>
          </div>
        ) : null}

        <div className="flex flex-col gap-3 border-t pt-4 sm:flex-row sm:items-end">
          <div className="flex-1 space-y-2">
            <Label htmlFor="import-branch">Branch (optional)</Label>
            <Input
              id="import-branch"
              className="h-11 rounded-full bg-background px-4"
              value={branchInput}
              onChange={(event) => {
                setBranchInput(event.target.value);
                setBranchError(null);
              }}
              placeholder={
                repository.default_branch
                  ? `Default: ${repository.default_branch}`
                  : "Repository default branch"
              }
              aria-invalid={Boolean(branchError)}
              disabled={isTracking || startMutation.isPending}
            />
            {branchError ? (
              <p className="text-sm text-destructive" role="alert">
                {branchError}
              </p>
            ) : (
              <p className="text-xs text-muted-foreground">
                Leave empty to import the current head of{" "}
                {repository.default_branch ?? "the default branch"}.
              </p>
            )}
          </div>
          <Button
            type="button"
            size="lg"
            onClick={handleStart}
            disabled={isTracking || startMutation.isPending}
          >
            {startMutation.isPending ? (
              <>
                <LoaderCircle className="animate-spin" aria-hidden />
                Starting…
              </>
            ) : isTracking ? (
              "Import in progress…"
            ) : latestJob ? (
              "Import again"
            ) : (
              "Import repository"
            )}
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
