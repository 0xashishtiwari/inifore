import { apiClient } from "@/lib/api-client";
import type {
  PaginatedFindingsResponse,
  PaginatedScansResponse,
  RepositoryScanResponse,
  ScanFindingFilters,
  ScanFindingResponse,
  ScanSummaryResponse,
  StartRepositoryScanRequest,
} from "@/types/api";

/**
 * Repository scan endpoints (backend app/api/v1/repository_scans.py):
 * - POST /github/repositories/{id}/scans              -> 202 new job, 200 active duplicate
 * - GET  /github/repositories/{id}/scans              -> paginated scan history
 * - GET  /github/repositories/{id}/scans/latest       -> most recent scan (404 if none)
 * - GET  /github/repositories/{id}/scans/{scanId}     -> one job's status
 * - GET  /github/repositories/{id}/scans/{scanId}/summary
 * - GET  /github/repositories/{id}/scans/{scanId}/findings (filterable, paginated)
 * - GET  /github/repositories/{id}/scans/{scanId}/findings/{findingId}
 * - GET  /github/repositories/{id}/scans/{scanId}/report
 *
 * Static analysis runs in a Celery worker over the latest successful
 * import's workspace; these calls only start/poll jobs and read results.
 */

function scansBase(repositoryId: string): string {
  return `/github/repositories/${repositoryId}/scans`;
}

function queryString(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "" || value === "all") continue;
    search.set(key, String(value));
  }
  const serialized = search.toString();
  return serialized ? `?${serialized}` : "";
}

export async function startRepositoryScan(
  repositoryId: string,
  importId?: string | null,
): Promise<RepositoryScanResponse> {
  const payload: StartRepositoryScanRequest = importId
    ? { import_id: importId, repository_import_id: importId }
    : {};
  const { data } = await apiClient.post<RepositoryScanResponse>(
    scansBase(repositoryId),
    payload,
  );
  return data;
}

export async function getRepositoryScan(
  repositoryId: string,
  scanId: string,
): Promise<RepositoryScanResponse> {
  const { data } = await apiClient.get<RepositoryScanResponse>(
    `${scansBase(repositoryId)}/${scanId}`,
  );
  return data;
}

export async function getLatestRepositoryScan(
  repositoryId: string,
): Promise<RepositoryScanResponse> {
  const { data } = await apiClient.get<RepositoryScanResponse>(
    `${scansBase(repositoryId)}/latest`,
  );
  return data;
}

export async function listRepositoryScans(
  repositoryId: string,
  options: { limit?: number; offset?: number } = {},
): Promise<PaginatedScansResponse> {
  const { data } = await apiClient.get<PaginatedScansResponse>(
    `${scansBase(repositoryId)}${queryString({ limit: options.limit, offset: options.offset })}`,
  );
  return data;
}

export async function getScanSummary(
  repositoryId: string,
  scanId: string,
): Promise<ScanSummaryResponse> {
  const { data } = await apiClient.get<ScanSummaryResponse>(
    `${scansBase(repositoryId)}/${scanId}/summary`,
  );
  return data;
}

export async function listScanFindings(
  repositoryId: string,
  scanId: string,
  filters: ScanFindingFilters = {},
): Promise<PaginatedFindingsResponse> {
  const query = queryString({
    language: filters.language,
    provider: filters.provider,
    integration_type: filters.integrationType,
    resolution_status: filters.resolutionStatus,
    detection_method: filters.detectionMethod,
    http_method: filters.httpMethod,
    classification: filters.classification,
    hostname: filters.hostname,
    min_confidence: filters.minConfidence,
    limit: filters.limit,
    offset: filters.offset,
  });
  const { data } = await apiClient.get<PaginatedFindingsResponse>(
    `${scansBase(repositoryId)}/${scanId}/findings${query}`,
  );
  // Backend returns both `items` and `findings`; normalize to items.
  return { ...data, items: data.items ?? data.findings ?? [] };
}

export async function getScanFinding(
  repositoryId: string,
  scanId: string,
  findingId: string,
): Promise<ScanFindingResponse> {
  const { data } = await apiClient.get<ScanFindingResponse>(
    `${scansBase(repositoryId)}/${scanId}/findings/${findingId}`,
  );
  return data;
}
