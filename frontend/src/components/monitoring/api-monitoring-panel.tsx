"use client";

import { useMemo, useState, type FormEvent } from "react";

import { useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Clock3,
  ExternalLink,
  GitPullRequest,
  LoaderCircle,
  Pause,
  Play,
  Plus,
  Radar,
  RefreshCw,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";

import { ImportanceBadge } from "@/components/scans/scan-badges";
import { EmptyState } from "@/components/shared/empty-state";
import { ErrorAlert } from "@/components/shared/error-alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  monitoredApisQueryKey,
  useApiChanges,
  useApproveMonitoredApis,
  useCreateChangePullRequest,
  useMonitorSourceActions,
  useMonitoredApiAction,
  useMonitoredApis,
  useMonitoringSummary,
  usePullRequests,
  useRunAgentAnalysis,
} from "@/hooks/use-monitoring";
import { useLatestRepositoryScan } from "@/hooks/use-repository-scan";
import { ApiError } from "@/lib/api-client";
import { formatDateTime } from "@/lib/format";
import { cn } from "@/lib/utils";
import type {
  ApiChangeEventResponse,
  GitHubRepositoryResponse,
  MonitorSourceType,
  MonitoredAPIResponse,
  PullRequestResponse,
} from "@/types/api";

const SOURCE_TYPE_OPTIONS: Array<{ value: MonitorSourceType; label: string }> = [
  { value: "openapi", label: "OpenAPI spec" },
  { value: "docs", label: "Documentation" },
  { value: "changelog", label: "Changelog" },
  { value: "endpoint", label: "Endpoint" },
  { value: "custom", label: "Custom URL" },
];

const selectClassName =
  "h-9 rounded-full border border-input bg-card px-3 text-sm text-foreground outline-none transition-colors focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50";

function VerdictBadge({ verdict }: { verdict: string }) {
  if (verdict === "MONITOR") {
    return (
      <Badge className="bg-emerald-600 text-white hover:bg-emerald-600/90 dark:bg-emerald-500 dark:text-emerald-950">
        Recommended to monitor
      </Badge>
    );
  }
  if (verdict === "IGNORE") return <Badge variant="outline">Ignore</Badge>;
  return <Badge variant="secondary">Needs review</Badge>;
}

function EligibilityBadge({ eligibility }: { eligibility: string }) {
  const styles: Record<string, string> = {
    READY_TO_MONITOR:
      "bg-emerald-500/10 text-emerald-700 ring-emerald-600/20 dark:text-emerald-300",
    NEEDS_CONTRACT_DISCOVERY:
      "bg-sky-500/10 text-sky-700 ring-sky-600/20 dark:text-sky-300",
    NEEDS_HOST_RESOLUTION:
      "bg-amber-500/10 text-amber-700 ring-amber-600/25 dark:text-amber-300",
    NEEDS_USER_REVIEW:
      "bg-amber-500/10 text-amber-700 ring-amber-600/25 dark:text-amber-300",
    NOT_MONITORABLE: "bg-muted text-muted-foreground ring-border",
    EXCLUDED: "bg-muted text-muted-foreground ring-border",
  };
  return (
    <span
      className={cn(
        "inline-flex h-5 items-center rounded-4xl px-2 text-[11px] font-medium ring-1",
        styles[eligibility] ?? styles.NOT_MONITORABLE,
      )}
    >
      {eligibility.replaceAll("_", " ").toLowerCase()}
    </span>
  );
}

function SeverityBadge({ severity }: { severity: string }) {
  if (severity === "BREAKING") return <Badge variant="destructive">Breaking</Badge>;
  if (severity === "NON_BREAKING") return <Badge variant="secondary">Non-breaking</Badge>;
  return <Badge variant="outline">Info</Badge>;
}

function PrStatusBadge({ status }: { status: string }) {
  switch (status) {
    case "CREATED":
      return (
        <Badge className="bg-emerald-600 text-white hover:bg-emerald-600/90 dark:bg-emerald-500 dark:text-emerald-950">
          PR open
        </Badge>
      );
    case "FAILED":
      return <Badge variant="destructive">PR failed</Badge>;
    case "SKIPPED":
      return <Badge variant="outline">PR skipped</Badge>;
    default:
      return <Badge variant="secondary">PR pending</Badge>;
  }
}

function operationLabel(op: MonitoredAPIResponse["operations"][number]): string {
  const parts = [op.operation ?? op.http_method ?? "API call"];
  if (op.http_method && op.operation !== op.http_method) parts.unshift(op.http_method);
  return parts.join(" ");
}

// --- Monitored (approved) API card with sources -------------------------------

function MonitoredApiCard({
  api,
  repositoryId,
}: {
  api: MonitoredAPIResponse;
  repositoryId: string;
}) {
  const actions = useMonitoredApiAction(repositoryId);
  const sourceActions = useMonitorSourceActions(repositoryId);
  const [sourceType, setSourceType] = useState<MonitorSourceType>("openapi");
  const [sourceUrl, setSourceUrl] = useState("");
  const paused = api.monitoring_status === "PAUSED";
  const busy =
    actions.checkNow.isPending ||
    actions.pause.isPending ||
    actions.resume.isPending ||
    sourceActions.create.isPending;

  const handleAddSource = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const url = sourceUrl.trim();
    if (!url) return;
    sourceActions.create.mutate(
      { monitoredApiId: api.id, payload: { source_type: sourceType, source_url: url } },
      { onSuccess: () => setSourceUrl("") },
    );
  };

  return (
    <Card>
      <CardHeader className="space-y-2 pb-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base">{api.service_name}</CardTitle>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="outline">
              {paused ? "Paused" : "Monitoring"}
            </Badge>
            <ImportanceBadge importance={api.importance} />
          </div>
        </div>
        <p className="font-mono text-xs text-muted-foreground">
          {[api.hostname, api.base_url].filter(Boolean).join(" · ") ||
            "Hostname/base URL unresolved — SDK-only integration"}
          {api.sdk_name ? ` · SDK: ${api.sdk_name}` : ""}
        </p>
        {api.approved_at ? (
          <p className="text-xs text-muted-foreground">
            Snapshot approved {formatDateTime(api.approved_at)} · last checked{" "}
            {formatDateTime(api.last_checked_at)}
          </p>
        ) : null}
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        <div className="flex flex-wrap gap-2">
          <Button
            type="button"
            size="sm"
            variant="outline"
            className="bg-card"
            disabled={busy}
            onClick={() => actions.checkNow.mutate(api.id)}
          >
            {actions.checkNow.isPending ? (
              <LoaderCircle className="animate-spin" aria-hidden />
            ) : (
              <RefreshCw aria-hidden />
            )}
            Check now
          </Button>
          {paused ? (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="bg-card"
              disabled={busy}
              onClick={() => actions.resume.mutate(api.id)}
            >
              <Play aria-hidden /> Resume
            </Button>
          ) : (
            <Button
              type="button"
              size="sm"
              variant="outline"
              className="bg-card"
              disabled={busy}
              onClick={() => actions.pause.mutate(api.id)}
            >
              <Pause aria-hidden /> Pause
            </Button>
          )}
        </div>

        <div className="space-y-1.5">
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
            Watched sources ({api.sources.length})
          </p>
          {api.sources.length === 0 ? (
            <p className="text-xs text-muted-foreground">
              No sources yet — add an OpenAPI spec, docs, or changelog URL below
              so changes can be detected.
            </p>
          ) : (
            <ul className="space-y-1.5">
              {api.sources.map((source) => (
                <li
                  key={source.id}
                  className="flex flex-wrap items-center gap-2 rounded-xl bg-muted/50 px-3 py-1.5 text-xs"
                >
                  <Badge variant="secondary">{source.source_type}</Badge>
                  <a
                    href={source.source_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex max-w-full items-center gap-1 font-mono hover:underline"
                    title={source.source_url}
                  >
                    <span className="truncate">{source.source_url}</span>
                    <ExternalLink className="size-3 shrink-0" aria-hidden />
                  </a>
                  <span className="text-muted-foreground">via {source.origin}</span>
                  {source.last_status ? (
                    <span className="text-muted-foreground">· {source.last_status}</span>
                  ) : null}
                  {!source.is_active ? (
                    <Badge variant="outline">inactive</Badge>
                  ) : null}
                  <span className="ml-auto inline-flex items-center gap-1">
                    <Button
                      type="button"
                      size="xs"
                      variant="ghost"
                      aria-label={source.is_active ? "Deactivate source" : "Activate source"}
                      disabled={sourceActions.update.isPending}
                      onClick={() =>
                        sourceActions.update.mutate({
                          monitoredApiId: api.id,
                          sourceId: source.id,
                          payload: { is_active: !source.is_active },
                        })
                      }
                    >
                      {source.is_active ? <Pause aria-hidden /> : <Play aria-hidden />}
                    </Button>
                    <Button
                      type="button"
                      size="xs"
                      variant="ghost"
                      aria-label="Delete source"
                      disabled={sourceActions.remove.isPending}
                      onClick={() =>
                        sourceActions.remove.mutate({
                          monitoredApiId: api.id,
                          sourceId: source.id,
                        })
                      }
                    >
                      <Trash2 aria-hidden />
                    </Button>
                  </span>
                </li>
              ))}
            </ul>
          )}
          <form onSubmit={handleAddSource} className="flex flex-wrap items-center gap-2 pt-1">
            <select
              value={sourceType}
              onChange={(event) => setSourceType(event.target.value as MonitorSourceType)}
              aria-label="Source type"
              className={selectClassName}
            >
              {SOURCE_TYPE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
            <Input
              type="url"
              required
              value={sourceUrl}
              onChange={(event) => setSourceUrl(event.target.value)}
              placeholder="https://api.example.com/openapi.json"
              aria-label="Source URL"
              className="min-w-52 flex-1"
            />
            <Button type="submit" size="sm" disabled={!sourceUrl.trim() || busy}>
              <Plus aria-hidden /> Add source
            </Button>
          </form>
          {sourceActions.create.error instanceof ApiError ? (
            <ErrorAlert title="Could not add source" message={sourceActions.create.error.message} />
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}

// --- Change + PR rows ----------------------------------------------------------

function ChangeRow({
  change,
  repositoryId,
}: {
  change: ApiChangeEventResponse;
  repositoryId: string;
}) {
  const createPr = useCreateChangePullRequest(repositoryId);
  const canCreatePr = change.status === "NEW" || change.status === "PR_FAILED";
  return (
    <li className="rounded-2xl border bg-card px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <SeverityBadge severity={change.severity} />
        <span className="font-medium">{change.service_name ?? "API"}</span>
        <Badge variant="outline">{change.status.replaceAll("_", " ")}</Badge>
        <span className="inline-flex items-center gap-1 text-xs text-muted-foreground">
          <Clock3 className="size-3.5" aria-hidden />
          {formatDateTime(change.created_at)}
        </span>
        <span className="ml-auto">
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
          ) : null}
        </span>
      </div>
      <p className="mt-1.5 text-sm">{change.summary}</p>
      {change.details.length > 0 ? (
        <ul className="mt-1.5 space-y-0.5 text-xs text-muted-foreground">
          {change.details.slice(0, 6).map((detail, index) => (
            <li key={`${detail.kind ?? "change"}-${index}`}>
              {detail.breaking ? "Breaking: " : ""}
              {detail.detail ?? detail.kind ?? "Change detected"}
            </li>
          ))}
          {change.details.length > 6 ? (
            <li>…and {change.details.length - 6} more</li>
          ) : null}
        </ul>
      ) : null}
      {createPr.error instanceof ApiError ? (
        <div className="mt-2">
          <ErrorAlert title="Could not queue pull request" message={createPr.error.message} />
        </div>
      ) : null}
    </li>
  );
}

function PullRequestRow({ pr }: { pr: PullRequestResponse }) {
  return (
    <li className="rounded-2xl border bg-card px-4 py-3">
      <div className="flex flex-wrap items-center gap-2">
        <PrStatusBadge status={pr.status} />
        <span className="font-medium">{pr.title}</span>
        {pr.pr_url ? (
          <a
            href={pr.pr_url}
            target="_blank"
            rel="noopener noreferrer"
            className="inline-flex items-center gap-1 text-sm font-medium text-primary hover:underline"
          >
            <GitPullRequest className="size-4" aria-hidden />
            #{pr.pr_number ?? ""} on GitHub
            <ExternalLink className="size-3.5" aria-hidden />
          </a>
        ) : null}
      </div>
      <p className="mt-1 font-mono text-xs text-muted-foreground">
        {pr.repository_full_name} · branch {pr.branch_name} → {pr.base_branch}
      </p>
      {pr.error_message ? (
        <p className="mt-1 text-xs text-destructive">{pr.error_message}</p>
      ) : null}
    </li>
  );
}

// --- Main panel ------------------------------------------------------------------

export function ApiMonitoringPanel({
  repository,
}: {
  repository: GitHubRepositoryResponse;
}) {
  const queryClient = useQueryClient();
  const [selected, setSelected] = useState<Set<string>>(new Set());

  const apisQuery = useMonitoredApis(repository.id);
  const changesQuery = useApiChanges(repository.id);
  const prsQuery = usePullRequests(repository.id);
  const summaryQuery = useMonitoringSummary();
  const latestScanQuery = useLatestRepositoryScan(repository.id);

  const runAnalysis = useRunAgentAnalysis(repository.id);
  const approveMany = useApproveMonitoredApis(repository.id);
  const actions = useMonitoredApiAction(repository.id);

  const apis = useMemo(
    () => apisQuery.data?.items ?? [],
    [apisQuery.data],
  );
  const pending = useMemo(
    () => apis.filter((api) => api.approval_status === "PENDING_REVIEW"),
    [apis],
  );
  const approved = useMemo(
    () => apis.filter((api) => api.approval_status === "APPROVED"),
    [apis],
  );
  const rejectedCount = apis.filter(
    (api) => api.approval_status === "REJECTED",
  ).length;
  const changes = changesQuery.data?.items ?? [];
  const pullRequests = prsQuery.data?.items ?? [];

  const latestScan = latestScanQuery.data ?? null;
  const canRunAnalysis =
    latestScan?.status === "COMPLETED" && !runAnalysis.isPending;

  const toggleSelected = (id: string) => {
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  };

  const handleRunAnalysis = () => {
    if (!latestScan) return;
    runAnalysis.mutate(latestScan.id, {
      onSuccess: () => {
        // The worker finishes moments later; refresh candidates shortly after.
        window.setTimeout(() => {
          void queryClient.invalidateQueries({
            queryKey: monitoredApisQueryKey(repository.id),
          });
        }, 3_000);
      },
    });
  };

  const handleApproveSelected = () => {
    if (selected.size === 0) return;
    approveMany.mutate([...selected], {
      onSuccess: () => setSelected(new Set()),
    });
  };

  const selectRecommended = () => {
    setSelected(
      new Set(
        pending
          .filter((api) => api.agent_verdict === "MONITOR")
          .map((api) => api.id),
      ),
    );
  };

  const firstError =
    apisQuery.error instanceof ApiError
      ? apisQuery.error
      : changesQuery.error instanceof ApiError
        ? changesQuery.error
        : prsQuery.error instanceof ApiError
          ? prsQuery.error
          : null;

  const summary = summaryQuery.data ?? null;

  return (
    <section id="api-monitoring" aria-label="Third-party API monitoring" className="scroll-mt-24 space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2 text-base">
            <Radar className="size-4.5 text-muted-foreground" aria-hidden />
            Third-party API monitoring
            {summary?.agent_llm_enabled ? (
              <Badge variant="secondary">
                <Sparkles aria-hidden /> Agent: {summary.agent_model ?? "Gemini"}
              </Badge>
            ) : (
              <Badge variant="outline">Agent: deterministic rules</Badge>
            )}
          </CardTitle>
          <p className="text-sm text-muted-foreground">
            The scanner reports everything it finds; the monitoring agent
            filters that noise down to the genuine third-party APIs your
            code actually calls (confirmed HTTP/SDK usage — no assets,
            links, internal routes, or unused dependencies). Approve the
            ones you want watched: Inifore snapshots them, re-checks their
            OpenAPI specs and docs, and opens a pull request when a
            breaking change is detected.
          </p>
        </CardHeader>
        <CardContent className="space-y-4">
          {firstError ? (
            <ErrorAlert title="Could not load monitoring data" message={firstError.message} />
          ) : null}
          {runAnalysis.error instanceof ApiError ? (
            <ErrorAlert title="Could not start agent analysis" message={runAnalysis.error.message} />
          ) : null}
          {approveMany.error instanceof ApiError ? (
            <ErrorAlert title="Could not approve APIs" message={approveMany.error.message} />
          ) : null}
          {actions.approve.error instanceof ApiError ? (
            <ErrorAlert title="Could not approve API" message={actions.approve.error.message} />
          ) : null}
          {actions.reject.error instanceof ApiError ? (
            <ErrorAlert title="Could not reject API" message={actions.reject.error.message} />
          ) : null}

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              disabled={!canRunAnalysis}
              title={
                latestScan?.status === "COMPLETED"
                  ? "Re-run the monitoring agent over the latest scan"
                  : "Run and complete a repository scan first"
              }
              onClick={handleRunAnalysis}
            >
              {runAnalysis.isPending ? (
                <LoaderCircle className="animate-spin" aria-hidden />
              ) : (
                <Sparkles aria-hidden />
              )}
              {runAnalysis.isPending ? "Agent queued…" : "Run agent analysis"}
            </Button>
            <p className="text-xs text-muted-foreground">
              {latestScan
                ? latestScan.status === "COMPLETED"
                  ? "Analysis runs automatically after each completed scan; re-run it here any time."
                  : "Complete a scan above and the agent will propose APIs to monitor."
                : "Import and scan this repository — the agent automatically proposes monitorable APIs after the scan."}
            </p>
          </div>

          {apisQuery.isPending ? (
            <div className="space-y-2" aria-label="Loading monitored APIs">
              <Skeleton className="h-20 w-full rounded-2xl" />
              <Skeleton className="h-20 w-full rounded-2xl" />
            </div>
          ) : pending.length === 0 && approved.length === 0 ? (
            <EmptyState
              icon={Radar}
              title="No monitorable APIs yet"
              description="Run a scan above. The agent will list the third-party APIs worth monitoring here for your approval — assets, links, and internal routes are filtered out automatically."
            />
          ) : (
            <>
              {pending.length > 0 ? (
                <section className="space-y-3" aria-labelledby="agent-candidates-heading">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 id="agent-candidates-heading" className="text-sm font-semibold tracking-wide">
                      Agent recommendations ({pending.length} awaiting approval)
                    </h3>
                    <div className="flex flex-wrap gap-2">
                      <Button type="button" size="sm" variant="outline" className="bg-card" onClick={selectRecommended}>
                        Select recommended
                      </Button>
                      <Button
                        type="button"
                        size="sm"
                        disabled={selected.size === 0 || approveMany.isPending}
                        onClick={handleApproveSelected}
                      >
                        {approveMany.isPending ? (
                          <LoaderCircle className="animate-spin" aria-hidden />
                        ) : (
                          <Check aria-hidden />
                        )}
                        Approve selected ({selected.size})
                      </Button>
                    </div>
                  </div>
                  <div className="grid gap-3 lg:grid-cols-2">
                    {pending.map((api) => (
                      <Card key={api.id} className="min-w-0">
                        <CardContent className="space-y-2 pt-4 text-sm">
                          <label className="flex cursor-pointer items-start gap-2.5">
                            <input
                              type="checkbox"
                              className="mt-1 size-4 shrink-0 accent-primary"
                              checked={selected.has(api.id)}
                              onChange={() => toggleSelected(api.id)}
                              aria-label={`Select ${api.service_name} for monitoring`}
                            />
                            <span className="min-w-0 flex-1">
                              <span className="flex flex-wrap items-center gap-1.5">
                                <span className="font-medium">{api.service_name}</span>
                                <VerdictBadge verdict={api.agent_verdict} />
                                <EligibilityBadge eligibility={api.eligibility} />
                                <ImportanceBadge importance={api.importance} />
                              </span>
                              <span className="mt-0.5 block font-mono text-xs text-muted-foreground">
                                {[api.hostname, api.base_url].filter(Boolean).join(" · ") ||
                                  "Hostname unresolved"}
                                {api.sdk_name ? ` · SDK: ${api.sdk_name}` : ""}
                                {api.http_client ? ` · via ${api.http_client}` : ""}
                              </span>
                            </span>
                          </label>
                          {api.agent_reasoning ? (
                            <p className="text-xs text-muted-foreground">
                              <span className="font-medium text-foreground">Agent: </span>
                              {api.agent_reasoning}
                              {api.agent_model ? ` (${api.agent_model})` : ""}
                            </p>
                          ) : null}
                          <p className="text-xs text-muted-foreground">
                            Confidence {Math.round(api.agent_confidence * 100)}% ·{" "}
                            {api.features.length > 0
                              ? `Features: ${api.features.join(", ")}`
                              : "Features: unknown"}
                            {api.unresolved_items.length > 0
                              ? ` · Unresolved: ${api.unresolved_items.length}`
                              : ""}
                          </p>
                          {api.operations.length > 0 ? (
                            <ul className="space-y-1 border-t pt-2 text-xs">
                              {api.operations.slice(0, 4).map((op, index) => (
                                <li key={`${op.operation ?? "op"}-${index}`} className="min-w-0">
                                  <span className="font-medium">{operationLabel(op)}</span>
                                  {op.endpoint ? (
                                    <span className="block truncate font-mono text-muted-foreground">
                                      {op.endpoint}
                                    </span>
                                  ) : null}
                                  {op.source_file ? (
                                    <span className="block truncate text-muted-foreground">
                                      {op.source_file}
                                      {op.line_number ? `:${op.line_number}` : ""}
                                    </span>
                                  ) : null}
                                </li>
                              ))}
                              {api.operations.length > 4 ? (
                                <li className="text-muted-foreground">
                                  …and {api.operations.length - 4} more operation(s)
                                </li>
                              ) : null}
                            </ul>
                          ) : null}
                          {api.source_files.length > 0 ? (
                            <p className="truncate text-xs text-muted-foreground" title={api.source_files.join(", ")}>
                              Source: {api.source_files.join(", ")}
                            </p>
                          ) : null}
                          {api.sources.length > 0 ? (
                            <p className="text-xs text-muted-foreground">
                              Will watch:{" "}
                              {api.sources
                                .map((s) => `${s.source_type} ${s.source_url}`)
                                .join(" · ")}
                            </p>
                          ) : null}
                          <div className="flex flex-wrap gap-2 border-t pt-2">
                            <Button
                              type="button"
                              size="sm"
                              disabled={actions.approve.isPending}
                              onClick={() => actions.approve.mutate(api.id)}
                            >
                              <Check aria-hidden /> Approve &amp; monitor
                            </Button>
                            <Button
                              type="button"
                              size="sm"
                              variant="outline"
                              className="bg-card"
                              disabled={actions.reject.isPending}
                              onClick={() => actions.reject.mutate(api.id)}
                            >
                              <X aria-hidden /> Reject
                            </Button>
                          </div>
                        </CardContent>
                      </Card>
                    ))}
                  </div>
                  {rejectedCount > 0 ? (
                    <p className="text-xs text-muted-foreground">
                      {rejectedCount} API(s) rejected previously (hidden; a new
                      scan that re-evidences them will ask again).
                    </p>
                  ) : null}
                </section>
              ) : null}

              {approved.length > 0 ? (
                <section className="space-y-3" aria-labelledby="monitored-apis-heading">
                  <h3 id="monitored-apis-heading" className="text-sm font-semibold tracking-wide">
                    Monitoring snapshot ({approved.length} approved)
                  </h3>
                  <div className="grid gap-3 lg:grid-cols-2">
                    {approved.map((api) => (
                      <MonitoredApiCard key={api.id} api={api} repositoryId={repository.id} />
                    ))}
                  </div>
                </section>
              ) : null}
            </>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-base">
            <GitPullRequest className="size-4.5 text-muted-foreground" aria-hidden />
            Detected API changes
            {changes.length > 0 ? (
              <Badge variant="secondary">{changes.length}</Badge>
            ) : null}
          </CardTitle>
          <p className="text-sm text-muted-foreground">
            Contract and documentation changes found while checking your
            approved APIs. Breaking changes can be turned into a pull
            request on this repository.
          </p>
        </CardHeader>
        <CardContent>
          {changesQuery.isPending ? (
            <div className="space-y-2" aria-label="Loading API changes">
              <Skeleton className="h-16 w-full rounded-2xl" />
            </div>
          ) : changes.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No changes detected yet. Approve an API above and check it —
              the first check sets the baseline contract.
            </p>
          ) : (
            <ul className="space-y-2">
              {changes.map((change) => (
                <ChangeRow key={change.id} change={change} repositoryId={repository.id} />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-2">
          <CardTitle className="flex items-center gap-2 text-base">
            <GitPullRequest className="size-4.5 text-muted-foreground" aria-hidden />
            Migration pull requests
          </CardTitle>
          <p className="text-sm text-muted-foreground">
            Pull requests Inifore opened on this repository describing
            detected API changes and the call sites to update.
          </p>
        </CardHeader>
        <CardContent>
          {prsQuery.isPending ? (
            <div className="space-y-2" aria-label="Loading pull requests">
              <Skeleton className="h-16 w-full rounded-2xl" />
            </div>
          ) : pullRequests.length === 0 ? (
            <p className="text-sm text-muted-foreground">
              No pull requests yet. When a breaking change is detected,
              Inifore opens one automatically (if the GitHub App has
              Contents + Pull requests write permissions) or you can
              create it from a change above.
            </p>
          ) : (
            <ul className="space-y-2">
              {pullRequests.map((pr) => (
                <PullRequestRow key={pr.id} pr={pr} />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </section>
  );
}
