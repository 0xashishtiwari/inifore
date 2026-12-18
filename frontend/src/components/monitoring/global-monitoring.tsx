"use client";

import Link from "next/link";

import {
  ExternalLink,
  GitPullRequest,
  LoaderCircle,
  Radar,
} from "lucide-react";

import { ErrorAlert } from "@/components/shared/error-alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  useAllApiChanges,
  useAllMonitoredApis,
  useAllPullRequests,
  useCreateChangePullRequest,
  useMonitoringSummary,
} from "@/hooks/use-monitoring";
import { ApiError } from "@/lib/api-client";
import { formatDateTime } from "@/lib/format";
import type {
  ApiChangeEventResponse,
  PullRequestResponse,
} from "@/types/api";

function GlobalChangeRow({ change }: { change: ApiChangeEventResponse }) {
  const createPr = useCreateChangePullRequest(change.repository_id);
  const canCreatePr = change.status === "NEW" || change.status === "PR_FAILED";
  return (
    <TableRow>
      <TableCell>
        <span className="font-medium">{change.service_name ?? "API"}</span>
        <span className="block max-w-md truncate text-xs text-muted-foreground" title={change.summary}>
          {change.summary}
        </span>
      </TableCell>
      <TableCell>
        <Badge
          variant={
            change.severity === "BREAKING"
              ? "destructive"
              : change.severity === "NON_BREAKING"
                ? "secondary"
                : "outline"
          }
        >
          {change.severity.replaceAll("_", " ")}
        </Badge>
      </TableCell>
      <TableCell className="text-xs">
        <Link
          href={`/dashboard/repositories/${change.repository_id}#api-monitoring`}
          className="hover:underline"
        >
          {change.repository_full_name ?? change.repository_id}
        </Link>
      </TableCell>
      <TableCell className="text-xs text-muted-foreground">
        {formatDateTime(change.created_at)}
      </TableCell>
      <TableCell>
        {canCreatePr ? (
          <Button
            type="button"
            size="sm"
            disabled={createPr.isPending}
            onClick={() => createPr.mutate(change.id)}
          >
            {createPr.isPending ? (
              <LoaderCircle className="animate-spin" aria-hidden />
            ) : (
              <GitPullRequest aria-hidden />
            )}
            Create PR
          </Button>
        ) : (
          <span className="text-xs text-muted-foreground">
            {change.status.replaceAll("_", " ")}
          </span>
        )}
      </TableCell>
    </TableRow>
  );
}

function GlobalPullRequestRow({ pr }: { pr: PullRequestResponse }) {
  return (
    <TableRow>
      <TableCell>
        <span className="font-medium">{pr.title}</span>
        <span className="block font-mono text-xs text-muted-foreground">
          {pr.branch_name} → {pr.base_branch}
        </span>
        {pr.error_message ? (
          <span className="block text-xs text-destructive">{pr.error_message}</span>
        ) : null}
      </TableCell>
      <TableCell>
        <Badge
          variant={pr.status === "CREATED" ? "default" : pr.status === "FAILED" ? "destructive" : "outline"}
        >
          {pr.status}
        </Badge>
      </TableCell>
      <TableCell className="text-xs">
        <Link href={`/dashboard/repositories/${pr.repository_id}#api-monitoring`} className="hover:underline">
          {pr.repository_full_name ?? pr.repository_id}
        </Link>
      </TableCell>
      <TableCell>
        {pr.pr_url ? (
          <a
            href={pr.pr_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-sm font-medium text-primary hover:underline"
          >
            #{pr.pr_number ?? ""}
            <ExternalLink className="size-3.5" aria-hidden />
          </a>
        ) : (
          <span className="text-xs text-muted-foreground">—</span>
        )}
      </TableCell>
    </TableRow>
  );
}

export function GlobalMonitoring() {
  const summaryQuery = useMonitoringSummary();
  const apisQuery = useAllMonitoredApis();
  const changesQuery = useAllApiChanges();
  const prsQuery = useAllPullRequests();

  const summary = summaryQuery.data ?? null;
  const apis = apisQuery.data?.items ?? [];
  const changes = changesQuery.data?.items ?? [];
  const pullRequests = prsQuery.data?.items ?? [];

  const error =
    summaryQuery.error instanceof ApiError
      ? summaryQuery.error
      : apisQuery.error instanceof ApiError
        ? apisQuery.error
        : changesQuery.error instanceof ApiError
          ? changesQuery.error
          : prsQuery.error instanceof ApiError
            ? prsQuery.error
            : null;

  const stats: Array<{ label: string; value: number; hint: string }> = [
    {
      label: "Awaiting approval",
      value: summary?.pending_review ?? 0,
      hint: "Agent candidates in your repositories",
    },
    {
      label: "Being monitored",
      value: summary?.monitoring ?? 0,
      hint: summary?.paused
        ? `${summary.paused} paused`
        : "Approved APIs checked on a schedule",
    },
    {
      label: "New breaking changes",
      value: summary?.breaking_changes ?? 0,
      hint: `${summary?.new_changes ?? 0} new change(s) total`,
    },
    {
      label: "Pull requests created",
      value: summary?.pull_requests_created ?? 0,
      hint:
        summary?.agent_llm_enabled
          ? `Agent: ${summary.agent_model ?? "Gemini"}`
          : "Deterministic agent rules (no Gemini key)",
    },
  ];

  return (
    <div className="space-y-6">
      <div>
        <h1 className="flex items-center gap-2.5 text-2xl font-semibold tracking-tight sm:text-3xl">
          <Radar className="size-7 text-muted-foreground" aria-hidden />
          API monitoring
        </h1>
        <p className="mt-2 max-w-2xl text-sm text-muted-foreground">
          Every third-party API you approved for monitoring, across all
          repositories — plus detected changes and the pull requests
          opened for them. Open a repository to approve new candidates
          or edit watched sources.
        </p>
      </div>

      {error ? (
        <ErrorAlert title="Could not load monitoring data" message={error.message} />
      ) : null}

      <section
        aria-label="Monitoring summary"
        className="grid grid-cols-2 gap-px overflow-hidden rounded-3xl bg-border ring-1 ring-border lg:grid-cols-4"
      >
        {stats.map((stat) => (
          <div key={stat.label} className="bg-card px-6 py-5">
            <p className="text-xs font-bold tracking-wide text-muted-foreground uppercase">
              {stat.label}
            </p>
            {summaryQuery.isPending ? (
              <Skeleton className="mt-2 h-8 w-16" />
            ) : (
              <p className="mt-1 text-3xl font-semibold tracking-tight">{stat.value}</p>
            )}
            <p className="mt-1 text-xs text-muted-foreground">{stat.hint}</p>
          </div>
        ))}
      </section>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="text-base">
            Monitored APIs ({apis.length})
          </CardTitle>
        </CardHeader>
        <CardContent>
          {apisQuery.isPending ? (
            <div className="space-y-2" aria-label="Loading monitored APIs">
              <Skeleton className="h-12 w-full rounded-2xl" />
              <Skeleton className="h-12 w-full rounded-2xl" />
            </div>
          ) : apis.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              Nothing here yet. Open a repository, run a scan, and approve
              the agent&apos;s recommended APIs to start monitoring them.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Service</TableHead>
                  <TableHead>Repository</TableHead>
                  <TableHead>Verdict</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Last checked</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {apis.map((api) => (
                  <TableRow key={api.id}>
                    <TableCell>
                      <Link
                        href={`/dashboard/repositories/${api.repository_id}#api-monitoring`}
                        className="font-medium hover:underline"
                      >
                        {api.service_name}
                      </Link>
                      <span className="block font-mono text-xs text-muted-foreground">
                        {[api.hostname, api.base_url].filter(Boolean).join(" · ") || "—"}
                      </span>
                    </TableCell>
                    <TableCell className="text-xs">
                      {api.repository_full_name ?? api.repository_id}
                    </TableCell>
                    <TableCell>
                      <Badge
                        variant={api.agent_verdict === "MONITOR" ? "default" : "secondary"}
                      >
                        {api.agent_verdict === "MONITOR"
                          ? "Recommended"
                          : api.agent_verdict === "IGNORE"
                            ? "Ignore"
                            : "Review"}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-xs">
                      {api.approval_status.replaceAll("_", " ")}
                      {api.approval_status === "APPROVED"
                        ? ` · ${api.monitoring_status.toLowerCase()}`
                        : ""}
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      {formatDateTime(api.last_checked_at)}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-base">
            <GitPullRequest className="size-4.5 text-muted-foreground" aria-hidden />
            Detected changes ({changes.length})
          </CardTitle>
        </CardHeader>
        <CardContent>
          {changesQuery.isPending ? (
            <Skeleton className="h-16 w-full rounded-2xl" />
          ) : changes.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No changes detected across your repositories yet.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Change</TableHead>
                  <TableHead>Severity</TableHead>
                  <TableHead>Repository</TableHead>
                  <TableHead>Detected</TableHead>
                  <TableHead>Action</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {changes.map((change) => (
                  <GlobalChangeRow key={change.id} change={change} />
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-base">
            <GitPullRequest className="size-4.5 text-muted-foreground" aria-hidden />
            Pull requests ({pullRequests.length})
          </CardTitle>
        </CardHeader>
        <CardContent>
          {prsQuery.isPending ? (
            <Skeleton className="h-16 w-full rounded-2xl" />
          ) : pullRequests.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No pull requests yet. Breaking changes open one automatically
              when the GitHub App can write to your repositories.
            </p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Pull request</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Repository</TableHead>
                  <TableHead>GitHub</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {pullRequests.map((pr) => (
                  <GlobalPullRequestRow key={pr.id} pr={pr} />
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
