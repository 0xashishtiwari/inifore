"use client";

import { useMemo, useState } from "react";

import {
  ChevronLeft,
  ChevronRight,
  FileCode2,
  ScanSearch,
  Search,
  X,
} from "lucide-react";

import { EmptyState } from "@/components/shared/empty-state";
import { ErrorAlert } from "@/components/shared/error-alert";
import {
  ApiClassificationBadge,
  HttpMethodBadge,
  ImportanceBadge,
  ResolutionBadge,
  confidenceClasses,
  integrationCategoryLabel,
  integrationTypeLabel,
  languageLabel,
} from "@/components/scans/scan-badges";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useScanFindings } from "@/hooks/use-repository-scan";
import { ApiError } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import type { ScanFindingResponse, ScanSummaryResponse } from "@/types/api";

const INTEGRATION_OPTIONS = [
  { value: "all", label: "All types" },
  { value: "direct_http", label: "Direct HTTP" },
  { value: "sdk", label: "SDK" },
  { value: "configuration", label: "Configuration" },
  { value: "dependency", label: "Dependency" },
];

const RESOLUTION_OPTIONS = [
  { value: "all", label: "All resolutions" },
  { value: "confirmed", label: "Confirmed" },
  { value: "inferred", label: "Inferred" },
  { value: "unresolved", label: "Unresolved" },
  { value: "sdk_detected", label: "SDK detected" },
];

const PAGE_SIZE_OPTIONS = [10, 20, 50];

const selectClassName =
  "h-10 rounded-full border border-input bg-card px-3 text-sm text-foreground outline-none transition-colors focus-visible:border-ring focus-visible:ring-3 focus-visible:ring-ring/50";

function endpointOf(finding: ScanFindingResponse): string {
  return finding.url ?? finding.url_template ?? "(no URL in source)";
}

function evidenceText(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value, null, 2);
}

function FindingDetailDialog({
  finding,
  onClose,
}: {
  finding: ScanFindingResponse | null;
  onClose: () => void;
}) {
  const evidence = finding?.evidence ?? {};
  const extraEntries = Object.entries(evidence).filter(
    ([key]) =>
      !["code", "pattern", "confidence_level", "provider_id", "resolution_reason"].includes(key),
  );
  const snippet =
    typeof evidence.code === "string"
      ? evidence.code
      : typeof evidence.pattern === "string"
        ? evidence.pattern
        : finding?.original_expression;

  const rows: Array<{ label: string; value: React.ReactNode }> = finding
    ? [
        {
          label: "Endpoint",
          value: (
            <span className="font-mono text-xs break-all">
              {endpointOf(finding)}
            </span>
          ),
        },
        {
          label: "Method / client",
          value: (
            <span className="inline-flex flex-wrap items-center gap-1.5">
              <HttpMethodBadge method={finding.http_method} />
              <span className="font-mono text-xs">
                {finding.http_client_library ?? "no HTTP client library"}
              </span>
            </span>
          ),
        },
        {
          label: "Provider / SDK",
          value: [
            finding.provider_name ?? finding.provider,
            finding.sdk_name,
            finding.sdk_package
              ? `${finding.sdk_package}${finding.dependency_version ? `@${finding.dependency_version}` : ""}`
              : null,
          ]
            .filter(Boolean)
            .join(" · ") || "—",
        },
        {
          label: "Hostname / base URL",
          value: (
            <span className="font-mono text-xs break-all">
              {[finding.hostname, finding.base_url].filter(Boolean).join(" · ") || "—"}
            </span>
          ),
        },
        {
          label: "Endpoint path",
          value: (
            <span className="font-mono text-xs break-all">
              {finding.endpoint_path || "—"}
            </span>
          ),
        },
        {
          label: "Language",
          value: `${languageLabel(finding.language)}${finding.framework ? ` · ${finding.framework}` : ""}`,
        },
        {
          label: "Source",
          value: (
            <span className="font-mono text-xs break-all">
              {finding.source_file}:{finding.line_number}
              {finding.end_line_number && finding.end_line_number !== finding.line_number
                ? `–${finding.end_line_number}`
                : ""}
            </span>
          ),
        },
        {
          label: "Enclosing scope",
          value:
            [finding.class_name, finding.function_name].filter(Boolean).join(" › ") || "—",
        },
        {
          label: "Detection",
          value: (
            <span className="font-mono text-xs">{finding.detection_method}</span>
          ),
        },
        {
          label: "Integration category",
          value: integrationCategoryLabel(finding.integration_category),
        },
        {
          label: "Importance",
          value: <ImportanceBadge importance={finding.importance} />,
        },
        {
          label: "Usage / application features",
          value: [
            finding.usage_level,
            finding.application_features.join(", ") || null,
          ]
            .filter(Boolean)
            .join(" · ") || "unknown",
        },
        {
          label: "Confidence",
          value: `${finding.confidence_level} (${Math.round(finding.confidence * 100)}%)`,
        },
      ]
    : [];

  return (
    <Dialog open={finding !== null} onOpenChange={(open) => (!open ? onClose() : undefined)}>
      <DialogContent className="max-h-[88vh] overflow-y-auto sm:max-w-2xl">
        {finding ? (
          <>
            <DialogHeader>
              <DialogTitle className="flex flex-wrap items-center gap-2 pr-8">
                <HttpMethodBadge method={finding.http_method} />
                <span className="font-mono text-sm break-all">{endpointOf(finding)}</span>
              </DialogTitle>
              <DialogDescription>
                {integrationTypeLabel(finding.integration_type)} finding ·{" "}
                {languageLabel(finding.language)}
                {finding.provider_name ? ` · ${finding.provider_name}` : ""}
              </DialogDescription>
            </DialogHeader>

            <div className="flex flex-wrap items-center gap-2">
              <ApiClassificationBadge classification={finding.api_classification} />
              <ResolutionBadge status={finding.resolution_status} />
              <span
                className={cn(
                  "inline-flex h-5 items-center rounded-4xl px-2 text-xs font-medium ring-1",
                  confidenceClasses(finding.confidence_level),
                )}
              >
                {finding.confidence_level} confidence
              </span>
              <Badge variant="outline">{integrationTypeLabel(finding.integration_type)}</Badge>
            </div>

            {snippet ? (
              <div className="space-y-1.5">
                <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                  Source evidence
                </p>
                <pre className="overflow-x-auto rounded-xl bg-muted px-4 py-3 font-mono text-xs whitespace-pre-wrap break-all">
                  {snippet}
                </pre>
              </div>
            ) : null}

            <dl className="space-y-2.5">
              {rows.map((row) => (
                <div
                  key={row.label}
                  className="flex flex-col gap-0.5 border-b py-2 last:border-0 sm:flex-row sm:items-start sm:justify-between sm:gap-4"
                >
                  <dt className="shrink-0 text-sm text-muted-foreground">{row.label}</dt>
                  <dd className="text-sm font-medium sm:text-right">{row.value}</dd>
                </div>
              ))}
            </dl>

            {typeof evidence.resolution_reason === "string" ? (
              <p className="text-sm text-muted-foreground">
                <span className="font-medium text-foreground">Resolution: </span>
                {evidence.resolution_reason}
              </p>
            ) : null}

            {finding.classification_reason ? (
              <p className="text-sm text-muted-foreground">
                <span className="font-medium text-foreground">Classification: </span>
                {finding.classification_reason}
              </p>
            ) : null}

            {extraEntries.length > 0 ? (
              <div className="space-y-1.5">
                <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                  Evidence details
                </p>
                <dl className="space-y-1.5">
                  {extraEntries.map(([key, value]) => (
                    <div key={key} className="flex flex-col gap-0.5 sm:flex-row sm:gap-3">
                      <dt className="shrink-0 font-mono text-xs text-muted-foreground">{key}</dt>
                      <dd className="font-mono text-xs break-all">{evidenceText(value)}</dd>
                    </div>
                  ))}
                </dl>
              </div>
            ) : null}

            {finding.original_expression &&
            finding.original_expression !== snippet ? (
              <div className="space-y-1.5">
                <p className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                  Original expression
                </p>
                <pre className="overflow-x-auto rounded-xl bg-muted px-4 py-3 font-mono text-xs whitespace-pre-wrap break-all">
                  {finding.original_expression}
                </pre>
              </div>
            ) : null}
          </>
        ) : null}
      </DialogContent>
    </Dialog>
  );
}

const CLASSIFICATION_OPTIONS = [
  { value: "INTERNAL_API", label: "Internal API" },
  { value: "LOCAL_OR_DEVELOPMENT", label: "Local / development" },
  { value: "CONFIGURATION_OR_DOCUMENTATION", label: "Configuration / documentation" },
  { value: "UNKNOWN_EXTERNAL", label: "Unknown external" },
  { value: "all", label: "All classifications" },
];

const CONFIDENCE_OPTIONS = [
  { value: "0", label: "Any confidence" },
  { value: "0.85", label: "High confidence only" },
  { value: "0.55", label: "Medium confidence+" },
];

interface ScanFindingsTableProps {
  repositoryId: string;
  scanId: string | null;
  summary: ScanSummaryResponse | null;
  enabled: boolean;
  /** "third-party" (default listing) or "diagnostic" (internal/unresolved). */
  variant?: "third-party" | "diagnostic";
}

export function ScanFindingsTable({
  repositoryId,
  scanId,
  summary,
  enabled,
  variant = "third-party",
}: ScanFindingsTableProps) {
  const isDiagnostic = variant === "diagnostic";
  const defaultIntegrationFilter = isDiagnostic ? "all" : "direct_http";
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(20);
  const [search, setSearch] = useState("");
  const [language, setLanguage] = useState("all");
  const [provider, setProvider] = useState("all");
  // The primary endpoints table lists actual outbound HTTP operations
  // only; SDK calls are integration evidence in the inventory above.
  const [integrationType, setIntegrationType] = useState(defaultIntegrationFilter);
  const [resolutionStatus, setResolutionStatus] = useState("all");
  const [classification, setClassification] = useState("INTERNAL_API");
  const [hostnameFilter, setHostnameFilter] = useState<string | null>(null);
  const [minConfidence, setMinConfidence] = useState("0");
  const [selected, setSelected] = useState<ScanFindingResponse | null>(null);

  // Filter changes restart pagination (event handlers, not an effect).
  const applyFilter = (setter: (value: string) => void, value: string) => {
    setter(value);
    setPage(1);
  };

  const findingsQuery = useScanFindings(
    repositoryId,
    scanId,
    {
      language: language === "all" ? null : language,
      provider: provider === "all" ? null : provider,
      integrationType: integrationType === "all" ? null : integrationType,
      resolutionStatus: resolutionStatus === "all" ? null : resolutionStatus,
      // Main listing relies on the backend default (THIRD_PARTY_API);
      // the diagnostic instance asks for an explicit classification.
      classification: isDiagnostic ? classification : null,
      hostname: hostnameFilter,
      minConfidence: Number(minConfidence) > 0 ? Number(minConfidence) : null,
      limit: pageSize,
      offset: (page - 1) * pageSize,
    },
    { enabled: enabled && Boolean(scanId) },
  );

  const data = findingsQuery.data;
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / pageSize));

  const languageOptions = useMemo(() => {
    const values = new Set<string>();
    for (const key of Object.keys(summary?.languages ?? {})) values.add(key);
    for (const item of data?.items ?? []) values.add(item.language);
    return [...values].sort();
  }, [summary, data]);

  const providerOptions = useMemo(() => {
    const values = new Set<string>();
    for (const providerName of summary?.sdks_detected ?? []) values.add(providerName);
    for (const item of data?.items ?? []) {
      if (item.provider_name) values.add(item.provider_name);
      if (item.provider) values.add(item.provider);
    }
    return [...values].sort();
  }, [summary, data]);

  const visibleItems = useMemo(() => {
    const term = search.trim().toLowerCase();
    const items = data?.items ?? [];
    if (!term) return items;
    return items.filter((item) =>
      [
        item.url,
        item.url_template,
        item.source_file,
        item.provider_name,
        item.sdk_name,
        item.sdk_package,
        item.function_name,
        item.class_name,
        item.http_client_library,
        item.hostname,
      ]
        .filter(Boolean)
        .join(" ")
        .toLowerCase()
        .includes(term),
    );
  }, [data, search]);

  const hasActiveFilters =
    search.trim() !== "" ||
    language !== "all" ||
    provider !== "all" ||
    integrationType !== defaultIntegrationFilter ||
    resolutionStatus !== "all" ||
    hostnameFilter !== null ||
    Number(minConfidence) > 0 ||
    (isDiagnostic && classification !== "INTERNAL_API");

  const clearFilters = () => {
    setPage(1);
    setSearch("");
    setLanguage("all");
    setProvider("all");
    setIntegrationType(defaultIntegrationFilter);
    setResolutionStatus("all");
    setHostnameFilter(null);
    setMinConfidence("0");
    setClassification("INTERNAL_API");
  };

  const error = findingsQuery.error;
  const showTable = enabled && scanId;

  return (
    <Card id={isDiagnostic ? "scan-diagnostics" : "scan-findings"}>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2 text-base">
          <ScanSearch className="size-4.5 text-muted-foreground" aria-hidden />
          {isDiagnostic ? "Diagnostics: internal & unresolved" : "Third-party API endpoints"}
          {showTable && data ? (
            <Badge variant="secondary">{total.toLocaleString()} findings</Badge>
          ) : null}
        </CardTitle>
        <p className="text-sm text-muted-foreground">
          {isDiagnostic
            ? "Findings deliberately excluded from the primary listing: the application's own routes, local-development endpoints, configuration/documentation URLs, and unresolved external calls. Select a row for the source evidence."
            : "Actual outbound HTTP operations to external services only (direct HTTP calls with a resolved or templated URL). SDK method calls are integration evidence in the inventory above, not endpoints; internal routes, localhost endpoints, and configuration/schema URLs are excluded (see diagnostics below). Select a row for the source evidence."}
        </p>
      </CardHeader>
      <CardContent className="space-y-4">
        {!showTable ? (
          <EmptyState
            icon={ScanSearch}
            title="No completed scan yet"
            description="Import the repository, then run a scan above. Discovered APIs will appear here once scanning completes."
          />
        ) : (
          <>
            {!isDiagnostic && (summary?.hostnames?.length ?? 0) > 0 ? (
              <div className="flex flex-wrap items-center gap-1.5">
                <span className="text-xs font-medium tracking-wide text-muted-foreground uppercase">
                  Hostnames
                </span>
                {summary?.hostnames.map((entry) => {
                  const active = hostnameFilter === entry.hostname;
                  return (
                    <button
                      key={entry.hostname}
                      type="button"
                      aria-pressed={active}
                      onClick={() => {
                        setHostnameFilter(active ? null : entry.hostname);
                        setPage(1);
                      }}
                      className={cn(
                        "inline-flex items-center gap-1.5 rounded-full px-3 py-1.5 font-mono text-xs font-medium ring-1 transition-colors",
                        active
                          ? "bg-primary text-primary-foreground ring-primary"
                          : "bg-card text-muted-foreground ring-border hover:text-foreground",
                      )}
                    >
                      {entry.hostname} · {entry.count}
                    </button>
                  );
                })}
                {hostnameFilter ? (
                  <Button
                    type="button"
                    variant="ghost"
                    size="xs"
                    onClick={() => {
                      setHostnameFilter(null);
                      setPage(1);
                    }}
                  >
                    <X aria-hidden />
                    Clear host
                  </Button>
                ) : null}
              </div>
            ) : null}
            <div className="flex flex-wrap items-center gap-2">
              <div className="relative min-w-52 flex-1 sm:max-w-64">
                <Search
                  className="pointer-events-none absolute top-1/2 left-3.5 size-4 -translate-y-1/2 text-muted-foreground"
                  aria-hidden
                />
                <Input
                  type="search"
                  value={search}
                  onChange={(event) => setSearch(event.target.value)}
                  placeholder="Filter loaded findings…"
                  aria-label="Filter loaded findings"
                  className="h-10 rounded-full bg-background pr-3 pl-9"
                />
              </div>
              <select
                value={integrationType}
                onChange={(event) => applyFilter(setIntegrationType, event.target.value)}
                aria-label="Filter by integration type"
                className={selectClassName}
              >
                {INTEGRATION_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              <select
                value={resolutionStatus}
                onChange={(event) => applyFilter(setResolutionStatus, event.target.value)}
                aria-label="Filter by resolution status"
                className={selectClassName}
              >
                {RESOLUTION_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              {languageOptions.length > 0 ? (
                <select
                  value={language}
                  onChange={(event) => applyFilter(setLanguage, event.target.value)}
                  aria-label="Filter by language"
                  className={selectClassName}
                >
                  <option value="all">All languages</option>
                  {languageOptions.map((value) => (
                    <option key={value} value={value}>
                      {languageLabel(value)}
                    </option>
                  ))}
                </select>
              ) : null}
              {providerOptions.length > 0 ? (
                <select
                  value={provider}
                  onChange={(event) => applyFilter(setProvider, event.target.value)}
                  aria-label="Filter by provider"
                  className={selectClassName}
                >
                  <option value="all">All providers</option>
                  {providerOptions.map((value) => (
                    <option key={value} value={value}>
                      {value}
                    </option>
                  ))}
                </select>
              ) : null}
              {isDiagnostic ? (
                <select
                  value={classification}
                  onChange={(event) => applyFilter(setClassification, event.target.value)}
                  aria-label="Filter by classification"
                  className={selectClassName}
                >
                  {CLASSIFICATION_OPTIONS.map((option) => (
                    <option key={option.value} value={option.value}>
                      {option.label}
                    </option>
                  ))}
                </select>
              ) : null}
              <select
                value={minConfidence}
                onChange={(event) => applyFilter(setMinConfidence, event.target.value)}
                aria-label="Filter by minimum confidence"
                className={selectClassName}
              >
                {CONFIDENCE_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </select>
              {hasActiveFilters ? (
                <Button type="button" variant="ghost" size="sm" onClick={clearFilters}>
                  <X aria-hidden />
                  Clear filters
                </Button>
              ) : null}
            </div>

            {error instanceof ApiError ? (
              <ErrorAlert title="Could not load findings" message={error.message} />
            ) : null}

            {findingsQuery.isPending ? (
              <div className="space-y-2" aria-label="Loading findings">
                {Array.from({ length: 5 }).map((_, i) => (
                  <Skeleton key={i} className="h-14 w-full rounded-2xl" />
                ))}
              </div>
            ) : total === 0 ? (
              <EmptyState
                icon={ScanSearch}
                title={hasActiveFilters ? "No findings match your filters" : "No API integrations discovered"}
                description={
                  hasActiveFilters
                    ? "Try a different integration type, resolution, language, or provider."
                    : "The static scanner found no external API usage in the scanned source. Runtime-generated or database-driven URLs may remain undiscoverable by design."
                }
              >
                {hasActiveFilters ? (
                  <Button type="button" variant="outline" onClick={clearFilters}>
                    Clear filters
                  </Button>
                ) : null}
              </EmptyState>
            ) : visibleItems.length === 0 ? (
              <EmptyState
                icon={Search}
                title="No loaded findings match your search"
                description="The text filter applies to the current page of results. Clear it or try another term."
              >
                <Button type="button" variant="outline" onClick={() => setSearch("")}>
                  Clear search
                </Button>
              </EmptyState>
            ) : (
              <>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead className="min-w-64">Endpoint</TableHead>
                      <TableHead>Hostname</TableHead>
                      <TableHead>Type</TableHead>
                      <TableHead>Language</TableHead>
                      <TableHead>Source</TableHead>
                      <TableHead>Resolution</TableHead>
                      <TableHead>Confidence</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {visibleItems.map((finding) => (
                      <TableRow
                        key={finding.id}
                        className="cursor-pointer"
                        onClick={() => setSelected(finding)}
                        tabIndex={0}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            setSelected(finding);
                          }
                        }}
                        aria-label={`View evidence for ${endpointOf(finding)}`}
                      >
                        <TableCell className="max-w-md whitespace-normal">
                          <span className="flex items-start gap-2">
                            <span className="mt-0.5 shrink-0">
                              <HttpMethodBadge method={finding.http_method} />
                            </span>
                            <span className="min-w-0">
                              <span
                                className="block truncate font-mono text-xs font-medium"
                                title={endpointOf(finding)}
                              >
                                {endpointOf(finding)}
                              </span>
                              {finding.sdk_name || finding.sdk_package ? (
                                <span className="mt-0.5 block truncate text-xs text-muted-foreground">
                                  {finding.sdk_name ?? finding.sdk_package}
                                  {finding.evidence?.operation
                                    ? ` · ${String(finding.evidence.operation)}`
                                    : ""}
                                </span>
                              ) : finding.http_client_library ? (
                                <span className="mt-0.5 block truncate font-mono text-xs text-muted-foreground">
                                  {finding.http_client_library}
                                </span>
                              ) : null}
                            </span>
                          </span>
                        </TableCell>
                        <TableCell className="font-mono text-xs">
                          {finding.hostname ?? "—"}
                        </TableCell>
                        <TableCell>
                          <div className="flex flex-col items-start gap-1">
                            <Badge variant="secondary">
                              {integrationTypeLabel(finding.integration_type)}
                            </Badge>
                            {finding.provider_name || finding.provider ? (
                              <span className="text-xs text-muted-foreground">
                                {finding.provider_name ?? finding.provider}
                              </span>
                            ) : null}
                          </div>
                        </TableCell>
                        <TableCell className="text-sm">
                          {languageLabel(finding.language)}
                        </TableCell>
                        <TableCell className="max-w-56 whitespace-normal">
                          <span className="flex items-start gap-1.5">
                            <FileCode2
                              className="mt-0.5 size-3.5 shrink-0 text-muted-foreground"
                              aria-hidden
                            />
                            <span className="min-w-0">
                              <span
                                className="block truncate font-mono text-xs"
                                title={`${finding.source_file}:${finding.line_number}`}
                              >
                                {finding.source_file}:{finding.line_number}
                              </span>
                              {finding.function_name || finding.class_name ? (
                                <span className="block truncate text-xs text-muted-foreground">
                                  {[finding.class_name, finding.function_name]
                                    .filter(Boolean)
                                    .join(" › ")}
                                </span>
                              ) : null}
                            </span>
                          </span>
                        </TableCell>
                        <TableCell>
                          <ResolutionBadge status={finding.resolution_status} />
                        </TableCell>
                        <TableCell>
                          <span
                            className={cn(
                              "inline-flex h-5 items-center rounded-4xl px-2 text-xs font-medium whitespace-nowrap ring-1",
                              confidenceClasses(finding.confidence_level),
                            )}
                            title={`${Math.round(finding.confidence * 100)}%`}
                          >
                            {finding.confidence_level} · {Math.round(finding.confidence * 100)}%
                          </span>
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>

                <div className="flex flex-wrap items-center justify-between gap-3">
                  <p className="text-xs text-muted-foreground">
                    Page {page} of {totalPages} · {total.toLocaleString()} total
                    {search.trim()
                      ? ` · ${visibleItems.length} match on this page`
                      : ""}
                  </p>
                  <div className="flex items-center gap-2">
                    <select
                      value={pageSize}
                      onChange={(event) => {
                        setPageSize(Number(event.target.value));
                        setPage(1);
                      }}
                      aria-label="Findings per page"
                      className={selectClassName}
                    >
                      {PAGE_SIZE_OPTIONS.map((size) => (
                        <option key={size} value={size}>
                          {size} / page
                        </option>
                      ))}
                    </select>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="bg-card"
                      disabled={page <= 1 || findingsQuery.isFetching}
                      onClick={() => setPage((current) => Math.max(1, current - 1))}
                    >
                      <ChevronLeft aria-hidden />
                      Previous
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="bg-card"
                      disabled={page >= totalPages || findingsQuery.isFetching}
                      onClick={() => setPage((current) => Math.min(totalPages, current + 1))}
                    >
                      Next
                      <ChevronRight aria-hidden />
                    </Button>
                  </div>
                </div>
              </>
            )}
          </>
        )}
      </CardContent>

      <FindingDetailDialog finding={selected} onClose={() => setSelected(null)} />
    </Card>
  );
}
