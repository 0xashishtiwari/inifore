"use client";

import { useEffect, useRef, useState } from "react";

import { useQueryClient } from "@tanstack/react-query";
import {
  CircleDashed,
  Clock3,
  FileSearch2,
  LoaderCircle,
  ScanSearch,
} from "lucide-react";

import { ScanFindingsTable } from "@/components/scans/scan-findings-table";
import {
  ApiClassificationBadge,
  ImportanceBadge,
  ScanStatusBadge,
  integrationCategoryLabel,
  languageLabel,
} from "@/components/scans/scan-badges";
import { ErrorAlert } from "@/components/shared/error-alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  isActiveScanStatus,
  latestScanQueryKey,
  scanHistoryQueryKey,
  useLatestRepositoryScan,
  useRepositoryScanHistory,
  useRepositoryScanStatus,
  useScanSummary,
  useStartRepositoryScan,
} from "@/hooks/use-repository-scan";
import { useLatestRepositoryImport } from "@/hooks/use-repository-import";
import { ApiError } from "@/lib/api-client";
import { formatDate, formatDateTime, formatDuration, shortSha } from "@/lib/format";
import { cn } from "@/lib/utils";
import type {
  GitHubRepositoryResponse,
  IntegrationRecordResponse,
  RepositoryScanResponse,
  ScanSummaryResponse,
} from "@/types/api";

function StatCell({
  label,
  value,
  hint,
}: {
  label: string;
  value: React.ReactNode;
  hint?: string;
}) {
  return (
    <div className="bg-card px-5 py-4">
      <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
        {label}
      </p>
      <p className="mt-1 text-2xl font-semibold tracking-tight">{value}</p>
      {hint ? <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

const INVENTORY_SECTIONS: Array<{
  title: string;
  description: string;
  matches: (integration: IntegrationRecordResponse) => boolean;
}> = [
  {
    title: "Confirmed API integrations",
    description:
      "Genuine external APIs actually invoked from source (SDK operations and/or outbound HTTP). One card per service.",
    matches: (i) => i.category === "API_INTEGRATION",
  },
  {
    title: "Integrations requiring review",
    description:
      "Plausible external usage whose destination or contract could not be established (unresolved hosts, SDKs without observed operations).",
    matches: (i) => i.category === "UNKNOWN_EXTERNAL" || i.category === "EXTERNAL_SDK",
  },
  {
    title: "External assets",
    description: "Images, media, and static files hosted by external providers.",
    matches: (i) => i.category === "EXTERNAL_ASSET",
  },
  {
    title: "External links",
    description: "Navigation, social, invite, and contact links — not API usage.",
    matches: (i) => i.category === "EXTERNAL_LINK",
  },
  {
    title: "Framework & utility dependencies",
    description:
      "Application frameworks and generic libraries (Next.js routing, React, helpers…). Infrastructure, never API integrations.",
    matches: (i) => i.category === "FRAMEWORK" || i.category === "UTILITY_LIBRARY",
  },
  {
    title: "Documentation & configuration references",
    description: "Schema, documentation, and configuration URLs referenced but not invoked.",
    matches: (i) => i.category === "CONFIGURATION_OR_DOCUMENTATION",
  },
];

function IntegrationRecordCard({ integration }: { integration: IntegrationRecordResponse }) {
  const usageStages = [
    ...new Set(
      integration.evidence
        .map((item) => item.usage_level)
        .filter((stage): stage is string => typeof stage === "string"),
    ),
  ];
  return (
    <Card key={integration.integration_key} className="min-w-0">
      <CardHeader className="space-y-2 pb-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base">{integration.service_name}</CardTitle>
          <div className="flex flex-wrap items-center gap-1.5">
            <Badge variant="outline">{integrationCategoryLabel(integration.category)}</Badge>
            <ImportanceBadge importance={integration.importance} />
          </div>
        </div>
        <p className="text-xs text-muted-foreground">
          {integration.hostname ?? "Hostname unresolved"} ·{" "}
          {integration.sdk_name ?? integration.http_client ?? "No SDK/client metadata"} ·{" "}
          {Math.round(integration.confidence * 100)}% detection confidence
          {integration.base_url ? ` · ${integration.base_url}` : ""}
          {integration.monitoring_eligibility &&
          integration.monitoring_eligibility !== "EXCLUDED"
            ? ` · monitoring: ${integration.monitoring_eligibility
                .replaceAll("_", " ")
                .toLowerCase()}`
            : ""}
        </p>
      </CardHeader>
      <CardContent className="space-y-2 text-sm">
        <p>
          <span className="font-medium">Features: </span>
          {integration.application_features.join(", ") || "unknown"}
        </p>
        <p>
          <span className="font-medium">SDK usage stages: </span>
          {usageStages.join(", ") || "none observed"}
        </p>
        <p>
          <span className="font-medium">Source files: </span>
          {integration.source_files.join(", ") || "—"}
        </p>
        {integration.operations.length > 0 ? (
          <ul className="space-y-1 border-t pt-2">
            {integration.operations.map((operation) => (
              <li
                key={`${operation.finding_id}:${operation.source_file}:${operation.line_number}`}
                className="min-w-0"
              >
                <span className="font-medium">{operation.operation}</span>
                {operation.http_method ? ` · ${operation.http_method}` : ""}
                {operation.endpoint ? (
                  <span className="block truncate font-mono text-xs text-muted-foreground">
                    {operation.endpoint}
                  </span>
                ) : null}
                <span className="block truncate text-xs text-muted-foreground">
                  {operation.source_file}:{operation.line_number}
                </span>
                {typeof operation.evidence.pattern === "string" ? (
                  <code className="block truncate text-xs text-muted-foreground">
                    {operation.evidence.pattern}
                  </code>
                ) : null}
              </li>
            ))}
          </ul>
        ) : null}
        {integration.unresolved_items.length > 0 ? (
          <p className="border-t pt-2 text-xs text-amber-700 dark:text-amber-300">
            Unresolved: {integration.unresolved_items.join(", ")}
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

function ScanSummaryDetails({ summary }: { summary: ScanSummaryResponse }) {
  const languageEntries = Object.entries(summary.languages ?? {}).sort(
    (a, b) => b[1] - a[1],
  );
  return (
    <div className="space-y-4">
      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-2xl bg-border ring-1 ring-border lg:grid-cols-4">
        <StatCell
          label="Confirmed API integrations"
          value={(summary.unique_confirmed_api_integrations ?? summary.api_integrations).toLocaleString()}
          hint={`${(summary.monitorable_integrations ?? 0).toLocaleString()} ready to monitor (host established)`}
        />
        <StatCell
          label="Active SDK integrations"
          value={(summary.active_sdk_integrations ?? summary.sdk_integrations_used).toLocaleString()}
          hint={`${summary.sdk_findings.toLocaleString()} SDK evidence rows`}
        />
        <StatCell
          label="Direct HTTP integrations"
          value={summary.direct_http_integrations.toLocaleString()}
          hint={`${summary.http_requests.toLocaleString()} HTTP evidence rows`}
        />
        <StatCell
          label="Unique API operations"
          value={(summary.unique_api_operations ?? 0).toLocaleString()}
          hint={`${summary.third_party_findings.toLocaleString()} operation evidence rows`}
        />
        <StatCell
          label="Monitorable integrations"
          value={(summary.monitorable_integrations ?? 0).toLocaleString()}
          hint="Hostname/base URL established by evidence"
        />
        <StatCell
          label="SDK dependencies only"
          value={(summary.sdk_dependency_only_integrations ?? 0).toLocaleString()}
          hint={`${summary.unused_sdk_dependencies.toLocaleString()} unused dependencies`}
        />
        <StatCell
          label="External asset providers"
          value={summary.external_asset_providers.toLocaleString()}
        />
        <StatCell
          label="External links"
          value={summary.external_links.toLocaleString()}
        />
        <StatCell
          label="Unknown findings"
          value={summary.unknown_external_findings.toLocaleString()}
          hint={`${(summary.unresolved_host_findings ?? summary.unresolved_findings).toLocaleString()} unresolved hosts`}
        />
        <StatCell
          label="Excluded findings"
          value={(summary.excluded_findings ?? 0).toLocaleString()}
          hint={`${(summary.framework_utility_dependencies ?? 0).toLocaleString()} framework/utility dependencies`}
        />
        <StatCell
          label="Raw evidence records"
          value={(summary.raw_evidence_records ?? summary.total_findings).toLocaleString()}
          hint="All scanner findings incl. diagnostics"
        />
        <StatCell
          label="Files scanned"
          value={summary.files_scanned.toLocaleString()}
          hint={`${summary.files_skipped.toLocaleString()} skipped${summary.files_failed ? ` · ${summary.files_failed} failed` : ""}`}
        />
      </div>

      {summary.integrations.length > 0 ? (
        <section className="space-y-3" aria-labelledby="integration-inventory-heading">
          <div className="flex items-center justify-between gap-3">
            <h3
              id="integration-inventory-heading"
              className="text-sm font-semibold tracking-wide"
            >
              Integration inventory
            </h3>
            <span className="text-xs text-muted-foreground">
              Grouped by evidence-backed service identity, split by category
            </span>
          </div>
          {INVENTORY_SECTIONS.map((section) => {
            const records = summary.integrations.filter(section.matches);
            if (records.length === 0) return null;
            return (
              <div key={section.title} className="space-y-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h4 className="text-sm font-medium">{section.title}</h4>
                  <Badge variant="secondary">{records.length}</Badge>
                </div>
                <p className="text-xs text-muted-foreground">{section.description}</p>
                <div className="grid gap-3 lg:grid-cols-2">
                  {records.map((integration) => (
                    <IntegrationRecordCard
                      key={integration.integration_key}
                      integration={integration}
                    />
                  ))}
                </div>
              </div>
            );
          })}
          <p className="text-xs text-muted-foreground">
            Raw evidence records (every individual finding, including
            excluded and unresolved ones) are in the findings and
            diagnostics tables below.
          </p>
        </section>
      ) : null}

      {summary.classification_counts &&
      Object.keys(summary.classification_counts).length > 0 ? (
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
            Classification
          </span>
          {Object.entries(summary.classification_counts).map(
            ([classification, count]) => (
              <span key={classification} className="inline-flex items-center gap-1">
                <ApiClassificationBadge classification={classification} />
                <span className="text-xs text-muted-foreground">× {count}</span>
              </span>
            ),
          )}
        </div>
      ) : null}

      <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
        <div className="flex flex-col gap-1 border-b py-2 sm:flex-row sm:items-center sm:justify-between">
          <dt className="text-muted-foreground">Duration</dt>
          <dd className="inline-flex items-center gap-1.5 font-medium">
            <Clock3 className="size-3.5 text-muted-foreground" aria-hidden />
            {formatDuration(summary.duration_seconds ?? summary.scan_duration)}
          </dd>
        </div>
        <div className="flex flex-col gap-1 border-b py-2 sm:flex-row sm:items-center sm:justify-between">
          <dt className="text-muted-foreground">Completed</dt>
          <dd className="font-medium">
            {formatDateTime(summary.completed_at ?? summary.started_at ?? summary.created_at)}
          </dd>
        </div>
      </dl>

      <div className="space-y-2.5">
        <div>
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
            Detected languages
          </p>
          {languageEntries.length > 0 ? (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {languageEntries.map(([language, count]) => {
                const unsupported = summary.unsupported_languages.includes(language);
                return (
                  <Badge
                    key={language}
                    variant={unsupported ? "outline" : "secondary"}
                    title={
                      unsupported
                        ? "Detected but not scanned — no adapter for this language yet"
                        : undefined
                    }
                  >
                    {languageLabel(language)} · {count}
                    {unsupported ? " (not scanned)" : ""}
                  </Badge>
                );
              })}
            </div>
          ) : (
            <p className="mt-1 text-sm text-muted-foreground">No source files detected.</p>
          )}
        </div>
        <div>
          <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
            SDKs detected
          </p>
          {summary.sdks_detected.length > 0 ? (
            <div className="mt-1.5 flex flex-wrap gap-1.5">
              {summary.sdks_detected.map((provider) => (
                <Badge key={provider} variant="outline">
                  {provider}
                </Badge>
              ))}
            </div>
          ) : (
            <p className="mt-1 text-sm text-muted-foreground">
              No known SDKs (OpenAI, Stripe, AWS, Google Cloud) detected.
            </p>
          )}
        </div>
      </div>
    </div>
  );
}

interface RepositoryScanPanelProps {
  repository: GitHubRepositoryResponse;
}

export function RepositoryScanPanel({ repository }: RepositoryScanPanelProps) {
  const queryClient = useQueryClient();
  const [activeScanId, setActiveScanId] = useState<string | null>(null);
  const [selectedScanId, setSelectedScanId] = useState<string | null>(null);
  const handledCompletion = useRef<string | null>(null);

  const latestImportQuery = useLatestRepositoryImport(repository.id);
  const latestScanQuery = useLatestRepositoryScan(repository.id);
  const historyQuery = useRepositoryScanHistory(repository.id, 5);
  const statusQuery = useRepositoryScanStatus(repository.id, activeScanId);
  const startMutation = useStartRepositoryScan(repository.id);

  const latestImport = latestImportQuery.data ?? null;
  const latestScan = latestScanQuery.data ?? null;
  const historyItems = historyQuery.data?.items ?? historyQuery.data?.scans ?? [];

  const viewedScanId =
    selectedScanId ?? activeScanId ?? latestScan?.id ?? null;
  const trackedScan =
    activeScanId && statusQuery.data?.id === activeScanId ? statusQuery.data : null;
  const basisScan: RepositoryScanResponse | null =
    trackedScan ??
    historyItems.find((scan) => scan.id === viewedScanId) ??
    (latestScan?.id === viewedScanId ? latestScan : null);

  const isViewingActive =
    Boolean(viewedScanId) &&
    viewedScanId === activeScanId &&
    (trackedScan === null || isActiveScanStatus(trackedScan.status));
  const isTerminal = basisScan?.status === "COMPLETED" || basisScan?.status === "FAILED";

  const summaryQuery = useScanSummary(repository.id, viewedScanId, {
    enabled: Boolean(basisScan && isTerminal),
  });
  const summary = summaryQuery.data ?? null;

  const hasCompletedImport = Boolean(latestImport?.id);
  const canStart = hasCompletedImport && !isViewingActive && !startMutation.isPending;

  // When the tracked scan finishes, refresh latest/history so the
  // summary and findings views pick up persisted results.
  useEffect(() => {
    if (
      trackedScan &&
      (trackedScan.status === "COMPLETED" || trackedScan.status === "FAILED") &&
      handledCompletion.current !== trackedScan.id
    ) {
      handledCompletion.current = trackedScan.id;
      void queryClient.invalidateQueries({ queryKey: latestScanQueryKey(repository.id) });
      void queryClient.invalidateQueries({ queryKey: scanHistoryQueryKey(repository.id) });
    }
  }, [trackedScan, queryClient, repository.id]);

  const latestScanError =
    latestScanQuery.error instanceof ApiError && latestScanQuery.error.status !== 404
      ? latestScanQuery.error
      : null;
  const latestImportError =
    latestImportQuery.error instanceof ApiError &&
    latestImportQuery.error.status !== 404
      ? latestImportQuery.error
      : null;
  const mutationError =
    startMutation.error instanceof ApiError ? startMutation.error : null;
  const statusError =
    statusQuery.error instanceof ApiError ? statusQuery.error : null;
  const summaryError =
    summaryQuery.error instanceof ApiError ? summaryQuery.error : null;

  const handleStart = () => {
    startMutation.mutate(latestImport?.id ?? null, {
      onSuccess: (scan) => {
        handledCompletion.current = null;
        setActiveScanId(scan.id);
        setSelectedScanId(scan.id);
      },
    });
  };

  const progress = basisScan?.progress ?? 0;

  return (
    <section id="api-scan" aria-label="Repository API scan" className="scroll-mt-24 space-y-6">
      <Card>
        <CardHeader>
          <CardTitle className="flex flex-wrap items-center gap-2 text-base">
            <ScanSearch className="size-4.5 text-muted-foreground" aria-hidden />
            Repository scan
            {basisScan ? <ScanStatusBadge status={basisScan.status} /> : null}
            {basisScan?.commit_sha ? (
              <span
                className="font-mono text-xs font-normal text-muted-foreground"
                title={basisScan.commit_sha}
              >
                {shortSha(basisScan.commit_sha)}
              </span>
            ) : null}
          </CardTitle>
          <p className="text-sm text-muted-foreground">
            Statically analyze the imported source for external API
            integrations — HTTP calls, SDK usage, configuration, and
            dependencies. The code is parsed, never executed.
          </p>
        </CardHeader>
        <CardContent className="space-y-4">
          {latestScanError ? (
            <ErrorAlert title="Could not load scan status" message={latestScanError.message} />
          ) : null}
          {latestImportError ? (
            <ErrorAlert title="Could not load import status" message={latestImportError.message} />
          ) : null}
          {mutationError ? (
            <ErrorAlert title="Could not start scan" message={mutationError.message} />
          ) : null}
          {statusError ? (
            <ErrorAlert title="Could not refresh scan status" message={statusError.message} />
          ) : null}
          {summaryError ? (
            <ErrorAlert title="Could not load scan summary" message={summaryError.message} />
          ) : null}
          {basisScan?.status === "FAILED" && basisScan.error_message ? (
            <ErrorAlert title="Scan failed" message={basisScan.error_message} />
          ) : null}

          {latestScanQuery.isPending || latestImportQuery.isPending ? (
            <div className="space-y-2" aria-label="Loading scan status">
              <Skeleton className="h-4 w-full" />
              <Skeleton className="h-4 w-2/3" />
            </div>
          ) : !hasCompletedImport && !basisScan ? (
            <p className="text-sm text-muted-foreground" role="status">
              <FileSearch2 className="mr-1.5 inline size-4 text-muted-foreground" aria-hidden />
              Import this repository first (panel above) — scanning runs over
              the imported, pinned source.
            </p>
          ) : basisScan && !isTerminal ? (
            <p className="text-sm text-muted-foreground">
              {basisScan.status === "PROCESSING"
                ? "Scanning in progress — analyzing source files for API integrations…"
                : "Queued — waiting for the background worker to pick it up. If this stalls, make sure the Celery worker is running."}
            </p>
          ) : summary ? (
            <ScanSummaryDetails summary={summary} />
          ) : basisScan?.status === "FAILED" ? (
            <p className="text-sm text-muted-foreground">
              This scan failed before producing results. Fix the problem and
              run the scan again.
            </p>
          ) : (
            <p className="text-sm text-muted-foreground">
              No scan has been run for this repository yet.
            </p>
          )}

          {basisScan && isActiveScanStatus(basisScan.status) ? (
            <div className="space-y-2.5">
              <div
                className="relative h-1.5 w-full overflow-hidden rounded-full bg-muted"
                role="progressbar"
                aria-valuenow={progress}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-label="Scan progress"
              >
                {progress > 0 ? (
                  <div
                    className="h-full rounded-full bg-primary transition-all duration-500"
                    style={{ width: `${Math.max(4, progress)}%` }}
                  />
                ) : (
                  <div className="import-indeterminate h-full w-1/3 rounded-full bg-primary" />
                )}
              </div>
              <p className="flex items-center gap-2 text-xs text-muted-foreground" role="status">
                <LoaderCircle className="size-3.5 animate-spin" aria-hidden />
                {basisScan.status === "PROCESSING" ? "Processing" : "Pending"}
                {progress > 0 ? ` · ${progress}%` : ""}
              </p>
            </div>
          ) : null}

          <div className="flex flex-col gap-3 border-t pt-4 sm:flex-row sm:items-center">
            <div className="flex-1 space-y-1">
              {historyItems.length > 0 ? (
                <>
                  <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                    Recent scans
                  </p>
                  <div className="flex flex-wrap gap-1.5">
                    {historyItems.map((scan) => (
                      <button
                        key={scan.id}
                        type="button"
                        onClick={() => setSelectedScanId(scan.id)}
                        aria-pressed={viewedScanId === scan.id}
                        className={cn(
                          "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 text-xs font-medium ring-1 transition-colors",
                          viewedScanId === scan.id
                            ? "bg-primary text-primary-foreground ring-primary"
                            : "bg-card text-muted-foreground ring-border hover:text-foreground",
                        )}
                      >
                        <CircleDashed
                          className={cn(
                            "size-3",
                            scan.status === "COMPLETED" && "text-emerald-500",
                            scan.status === "FAILED" && "text-destructive",
                            isActiveScanStatus(scan.status) && "animate-spin",
                          )}
                          aria-hidden
                        />
                        {formatDate(scan.completed_at ?? scan.created_at)}
                        {scan.status === "COMPLETED"
                          ? ` · ${scan.total_findings} findings`
                          : ` · ${scan.status.toLowerCase()}`}
                      </button>
                    ))}
                    {selectedScanId && latestScan && selectedScanId !== latestScan.id ? (
                      <Button
                        type="button"
                        variant="ghost"
                        size="xs"
                        onClick={() => setSelectedScanId(null)}
                      >
                        Back to latest
                      </Button>
                    ) : null}
                  </div>
                </>
              ) : (
                <p className="text-xs text-muted-foreground">
                  {latestImport
                    ? `Scanning the latest import (${shortSha(latestImport.commit_sha)}). Results appear here and in the findings table below.`
                    : "After a successful import you can scan the pinned source."}
                </p>
              )}
            </div>
            <Button
              type="button"
              size="lg"
              onClick={handleStart}
              disabled={!canStart}
              title={
                !hasCompletedImport
                  ? "Import the repository before scanning"
                  : undefined
              }
            >
              {startMutation.isPending ? (
                <>
                  <LoaderCircle className="animate-spin" aria-hidden />
                  Starting…
                </>
              ) : isViewingActive ? (
                "Scan in progress…"
              ) : latestScan ? (
                "Re-scan repository"
              ) : (
                "Scan repository"
              )}
            </Button>
          </div>
        </CardContent>
      </Card>

      <ScanFindingsTable
        key={`${viewedScanId ?? "no-scan"}-third-party`}
        repositoryId={repository.id}
        scanId={viewedScanId}
        summary={summary}
        enabled={basisScan?.status === "COMPLETED"}
      />

      <ScanFindingsTable
        key={`${viewedScanId ?? "no-scan"}-diagnostic`}
        repositoryId={repository.id}
        scanId={viewedScanId}
        summary={summary}
        enabled={basisScan?.status === "COMPLETED"}
        variant="diagnostic"
      />
    </section>
  );
}
