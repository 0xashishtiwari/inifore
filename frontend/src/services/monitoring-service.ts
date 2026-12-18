import { apiClient } from "@/lib/api-client";
import type {
  AgentAnalysisStartedResponse,
  ApproveResultResponse,
  CreateMonitorSourceRequest,
  MonitoredAPIResponse,
  MonitorSourceResponse,
  MonitoringSummaryResponse,
  PaginatedChangesResponse,
  PaginatedMonitoredApisResponse,
  PaginatedPullRequestsResponse,
  UpdateMonitorSourceRequest,
} from "@/types/api";

/**
 * Monitoring-agent endpoints (backend app/api/v1/monitoring.py):
 * - POST /github/repositories/{id}/scans/{scanId}/agent-analysis (202, queued)
 * - GET  /github/repositories/{id}/monitored-apis
 * - POST /github/repositories/{id}/monitored-apis/approve { ids }
 * - POST /github/repositories/{id}/monitored-apis/{apiId}/approve|reject|pause|resume
 * - POST /github/repositories/{id}/monitored-apis/{apiId}/check (202, queued)
 * - GET|POST|PATCH|DELETE …/monitored-apis/{apiId}/sources…
 * - GET  /github/repositories/{id}/api-changes
 * - POST /github/repositories/{id}/api-changes/{changeId}/create-pr (202)
 * - GET  /github/repositories/{id}/pull-requests
 * - GET  /monitoring/summary | /monitoring/monitored-apis | /monitoring/api-changes
 *        | /monitoring/pull-requests   (cross-repository views)
 */

function repoBase(repositoryId: string): string {
  return `/github/repositories/${repositoryId}`;
}

function queryString(
  params: Record<string, string | number | boolean | null | undefined>,
): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === null || value === undefined || value === "") continue;
    search.set(key, String(value));
  }
  const serialized = search.toString();
  return serialized ? `?${serialized}` : "";
}

export async function startAgentAnalysis(
  repositoryId: string,
  scanId: string,
): Promise<AgentAnalysisStartedResponse> {
  const { data } = await apiClient.post<AgentAnalysisStartedResponse>(
    `${repoBase(repositoryId)}/scans/${scanId}/agent-analysis`,
    {},
  );
  return data;
}

export async function listMonitoredApis(
  repositoryId: string,
  options: {
    approvalStatus?: string | null;
    agentVerdict?: string | null;
    limit?: number;
    offset?: number;
  } = {},
): Promise<PaginatedMonitoredApisResponse> {
  const query = queryString({
    approval_status: options.approvalStatus,
    agent_verdict: options.agentVerdict,
    limit: options.limit,
    offset: options.offset,
  });
  const { data } = await apiClient.get<PaginatedMonitoredApisResponse>(
    `${repoBase(repositoryId)}/monitored-apis${query}`,
  );
  return data;
}

export async function approveMonitoredApis(
  repositoryId: string,
  ids: string[],
): Promise<ApproveResultResponse> {
  const { data } = await apiClient.post<ApproveResultResponse>(
    `${repoBase(repositoryId)}/monitored-apis/approve`,
    { ids },
  );
  return data;
}

async function postMonitoredAction(
  repositoryId: string,
  monitoredApiId: string,
  action: "approve" | "reject" | "pause" | "resume",
): Promise<MonitoredAPIResponse> {
  const { data } = await apiClient.post<MonitoredAPIResponse>(
    `${repoBase(repositoryId)}/monitored-apis/${monitoredApiId}/${action}`,
    {},
  );
  return data;
}

export const approveMonitoredApi = (repositoryId: string, id: string) =>
  postMonitoredAction(repositoryId, id, "approve");
export const rejectMonitoredApi = (repositoryId: string, id: string) =>
  postMonitoredAction(repositoryId, id, "reject");
export const pauseMonitoredApi = (repositoryId: string, id: string) =>
  postMonitoredAction(repositoryId, id, "pause");
export const resumeMonitoredApi = (repositoryId: string, id: string) =>
  postMonitoredAction(repositoryId, id, "resume");

export async function checkMonitoredApiNow(
  repositoryId: string,
  monitoredApiId: string,
): Promise<{ monitored_api_id: string; status: string }> {
  const { data } = await apiClient.post<{
    monitored_api_id: string;
    status: string;
  }>(`${repoBase(repositoryId)}/monitored-apis/${monitoredApiId}/check`, {});
  return data;
}

export async function createMonitorSource(
  repositoryId: string,
  monitoredApiId: string,
  payload: CreateMonitorSourceRequest,
): Promise<MonitorSourceResponse> {
  const { data } = await apiClient.post<MonitorSourceResponse>(
    `${repoBase(repositoryId)}/monitored-apis/${monitoredApiId}/sources`,
    payload,
  );
  return data;
}

export async function updateMonitorSource(
  repositoryId: string,
  monitoredApiId: string,
  sourceId: string,
  payload: UpdateMonitorSourceRequest,
): Promise<MonitorSourceResponse> {
  const { data } = await apiClient.patch<MonitorSourceResponse>(
    `${repoBase(repositoryId)}/monitored-apis/${monitoredApiId}/sources/${sourceId}`,
    payload,
  );
  return data;
}

export async function deleteMonitorSource(
  repositoryId: string,
  monitoredApiId: string,
  sourceId: string,
): Promise<void> {
  await apiClient.delete(
    `${repoBase(repositoryId)}/monitored-apis/${monitoredApiId}/sources/${sourceId}`,
  );
}

export async function listApiChanges(
  repositoryId: string,
  options: { severity?: string | null; status?: string | null; limit?: number; offset?: number } = {},
): Promise<PaginatedChangesResponse> {
  const query = queryString({
    severity: options.severity,
    status: options.status,
    limit: options.limit,
    offset: options.offset,
  });
  const { data } = await apiClient.get<PaginatedChangesResponse>(
    `${repoBase(repositoryId)}/api-changes${query}`,
  );
  return data;
}

export async function createPullRequestForChange(
  repositoryId: string,
  changeId: string,
): Promise<{ change_event_id: string; status: string }> {
  const { data } = await apiClient.post<{ change_event_id: string; status: string }>(
    `${repoBase(repositoryId)}/api-changes/${changeId}/create-pr`,
    {},
  );
  return data;
}

export async function listPullRequests(
  repositoryId: string,
  options: { limit?: number; offset?: number } = {},
): Promise<PaginatedPullRequestsResponse> {
  const query = queryString({ limit: options.limit, offset: options.offset });
  const { data } = await apiClient.get<PaginatedPullRequestsResponse>(
    `${repoBase(repositoryId)}/pull-requests${query}`,
  );
  return data;
}

// --- Cross-repository (/monitoring/…) --------------------------------------

export async function getMonitoringSummary(): Promise<MonitoringSummaryResponse> {
  const { data } = await apiClient.get<MonitoringSummaryResponse>(
    "/monitoring/summary",
  );
  return data;
}

export async function listAllMonitoredApis(
  options: { approvalStatus?: string | null; limit?: number; offset?: number } = {},
): Promise<PaginatedMonitoredApisResponse> {
  const query = queryString({
    approval_status: options.approvalStatus,
    limit: options.limit,
    offset: options.offset,
  });
  const { data } = await apiClient.get<PaginatedMonitoredApisResponse>(
    `/monitoring/monitored-apis${query}`,
  );
  return data;
}

export async function listAllApiChanges(
  options: { severity?: string | null; limit?: number; offset?: number } = {},
): Promise<PaginatedChangesResponse> {
  const query = queryString({
    severity: options.severity,
    limit: options.limit,
    offset: options.offset,
  });
  const { data } = await apiClient.get<PaginatedChangesResponse>(
    `/monitoring/api-changes${query}`,
  );
  return data;
}

export async function listAllPullRequests(
  options: { limit?: number; offset?: number } = {},
): Promise<PaginatedPullRequestsResponse> {
  const query = queryString({ limit: options.limit, offset: options.offset });
  const { data } = await apiClient.get<PaginatedPullRequestsResponse>(
    `/monitoring/pull-requests${query}`,
  );
  return data;
}
