"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  getLatestRepositoryScan,
  getRepositoryScan,
  getScanSummary,
  listRepositoryScans,
  listScanFindings,
  startRepositoryScan,
} from "@/services/repository-scan-service";
import { ApiError } from "@/lib/api-client";
import type {
  RepositoryScanResponse,
  RepositoryScanStatus,
  ScanFindingFilters,
} from "@/types/api";

export const ACTIVE_SCAN_STATUSES: RepositoryScanStatus[] = ["PENDING", "PROCESSING"];

export function isActiveScanStatus(
  status: RepositoryScanStatus | undefined,
): boolean {
  return status !== undefined && ACTIVE_SCAN_STATUSES.includes(status);
}

export const latestScanQueryKey = (repositoryId: string) =>
  ["github", "repositories", repositoryId, "scans", "latest"] as const;

export const scanStatusQueryKey = (repositoryId: string, scanId: string) =>
  ["github", "repositories", repositoryId, "scans", scanId] as const;

export const scanHistoryQueryKey = (repositoryId: string) =>
  ["github", "repositories", repositoryId, "scans", "history"] as const;

export const scanSummaryQueryKey = (repositoryId: string, scanId: string) =>
  ["github", "repositories", repositoryId, "scans", scanId, "summary"] as const;

export const scanFindingsQueryKey = (
  repositoryId: string,
  scanId: string,
  filters: ScanFindingFilters,
) =>
  [
    "github",
    "repositories",
    repositoryId,
    "scans",
    scanId,
    "findings",
    filters.language ?? "",
    filters.provider ?? "",
    filters.integrationType ?? "",
    filters.resolutionStatus ?? "",
    filters.detectionMethod ?? "",
    filters.httpMethod ?? "",
    filters.classification ?? "",
    filters.hostname ?? "",
    filters.minConfidence ?? 0,
    filters.limit ?? 20,
    filters.offset ?? 0,
  ] as const;

/**
 * Most recent scan for a repository.
 * Resolves to null when the backend has none yet (404 is the API's
 * "no scan found" signal, not an error to surface).
 */
export function useLatestRepositoryScan(repositoryId: string) {
  return useQuery<RepositoryScanResponse | null>({
    queryKey: latestScanQueryKey(repositoryId),
    queryFn: async () => {
      try {
        return await getLatestRepositoryScan(repositoryId);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    },
    enabled: Boolean(repositoryId),
  });
}

/** Poll one scan job while it is PENDING/PROCESSING (2s interval). */
export function useRepositoryScanStatus(
  repositoryId: string,
  scanId: string | null,
) {
  return useQuery<RepositoryScanResponse>({
    queryKey: scanStatusQueryKey(repositoryId, scanId ?? ""),
    queryFn: () => getRepositoryScan(repositoryId, scanId as string),
    enabled: Boolean(repositoryId && scanId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return isActiveScanStatus(status) ? 2_000 : false;
    },
  });
}

/** Recent scan history (newest first) for the history picker. */
export function useRepositoryScanHistory(repositoryId: string, limit = 5) {
  return useQuery({
    queryKey: [...scanHistoryQueryKey(repositoryId), limit] as const,
    queryFn: () => listRepositoryScans(repositoryId, { limit, offset: 0 }),
    enabled: Boolean(repositoryId),
  });
}

/**
 * Aggregate summary for a scan. Enabled by the caller once the scan is
 * terminal (COMPLETED/FAILED) so counters reflect persisted results.
 */
export function useScanSummary(
  repositoryId: string,
  scanId: string | null,
  options: { enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: scanSummaryQueryKey(repositoryId, scanId ?? ""),
    queryFn: () => getScanSummary(repositoryId, scanId as string),
    enabled: Boolean(repositoryId && scanId) && (options.enabled ?? true),
  });
}

/** Filtered, paginated findings for a completed scan. */
export function useScanFindings(
  repositoryId: string,
  scanId: string | null,
  filters: ScanFindingFilters,
  options: { enabled?: boolean } = {},
) {
  return useQuery({
    queryKey: scanFindingsQueryKey(repositoryId, scanId ?? "", filters),
    queryFn: () => listScanFindings(repositoryId, scanId as string, filters),
    enabled: Boolean(repositoryId && scanId) && (options.enabled ?? true),
    placeholderData: (previous) => previous,
  });
}

/** Start a scan; invalidates latest/history views on success. */
export function useStartRepositoryScan(repositoryId: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (importId?: string | null) =>
      startRepositoryScan(repositoryId, importId),
    onSuccess: (scan) => {
      void queryClient.invalidateQueries({
        queryKey: latestScanQueryKey(repositoryId),
      });
      void queryClient.invalidateQueries({
        queryKey: scanHistoryQueryKey(repositoryId),
      });
      // Seed the status cache so polling starts from the returned job.
      queryClient.setQueryData(
        scanStatusQueryKey(repositoryId, scan.id),
        scan,
      );
    },
  });
}
