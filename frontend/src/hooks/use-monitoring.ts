"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  approveMonitoredApi,
  approveMonitoredApis,
  checkMonitoredApiNow,
  createMonitorSource,
  createPullRequestForChange,
  deleteMonitorSource,
  getMonitoringSummary,
  listAllApiChanges,
  listAllMonitoredApis,
  listAllPullRequests,
  listApiChanges,
  listMonitoredApis,
  listPullRequests,
  pauseMonitoredApi,
  rejectMonitoredApi,
  resumeMonitoredApi,
  startAgentAnalysis,
  updateMonitorSource,
} from "@/services/monitoring-service";
import type {
  CreateMonitorSourceRequest,
  UpdateMonitorSourceRequest,
} from "@/types/api";

export const monitoredApisQueryKey = (repositoryId: string) =>
  ["github", "repositories", repositoryId, "monitored-apis"] as const;

export const apiChangesQueryKey = (repositoryId: string) =>
  ["github", "repositories", repositoryId, "api-changes"] as const;

export const pullRequestsQueryKey = (repositoryId: string) =>
  ["github", "repositories", repositoryId, "pull-requests"] as const;

export const monitoringSummaryQueryKey = ["monitoring", "summary"] as const;
export const allMonitoredApisQueryKey = ["monitoring", "monitored-apis"] as const;
export const allChangesQueryKey = ["monitoring", "api-changes"] as const;
export const allPullRequestsQueryKey = ["monitoring", "pull-requests"] as const;

function invalidateRepositoryMonitoring(
  queryClient: ReturnType<typeof useQueryClient>,
  repositoryId: string,
) {
  void queryClient.invalidateQueries({
    queryKey: monitoredApisQueryKey(repositoryId),
  });
  void queryClient.invalidateQueries({ queryKey: apiChangesQueryKey(repositoryId) });
  void queryClient.invalidateQueries({
    queryKey: pullRequestsQueryKey(repositoryId),
  });
  void queryClient.invalidateQueries({ queryKey: monitoringSummaryQueryKey });
  void queryClient.invalidateQueries({ queryKey: allMonitoredApisQueryKey });
  void queryClient.invalidateQueries({ queryKey: allChangesQueryKey });
  void queryClient.invalidateQueries({ queryKey: allPullRequestsQueryKey });
}

// --- Queries -----------------------------------------------------------------

export function useMonitoredApis(repositoryId: string) {
  return useQuery({
    queryKey: monitoredApisQueryKey(repositoryId),
    queryFn: () => listMonitoredApis(repositoryId, { limit: 100 }),
    enabled: Boolean(repositoryId),
  });
}

export function useApiChanges(repositoryId: string) {
  return useQuery({
    queryKey: apiChangesQueryKey(repositoryId),
    queryFn: () => listApiChanges(repositoryId, { limit: 50 }),
    enabled: Boolean(repositoryId),
  });
}

export function usePullRequests(repositoryId: string) {
  return useQuery({
    queryKey: pullRequestsQueryKey(repositoryId),
    queryFn: () => listPullRequests(repositoryId, { limit: 50 }),
    enabled: Boolean(repositoryId),
  });
}

export function useMonitoringSummary() {
  return useQuery({
    queryKey: monitoringSummaryQueryKey,
    queryFn: getMonitoringSummary,
  });
}

export function useAllMonitoredApis() {
  return useQuery({
    queryKey: allMonitoredApisQueryKey,
    queryFn: () => listAllMonitoredApis({ limit: 100 }),
  });
}

export function useAllApiChanges() {
  return useQuery({
    queryKey: allChangesQueryKey,
    queryFn: () => listAllApiChanges({ limit: 50 }),
  });
}

export function useAllPullRequests() {
  return useQuery({
    queryKey: allPullRequestsQueryKey,
    queryFn: () => listAllPullRequests({ limit: 50 }),
  });
}

// --- Mutations ---------------------------------------------------------------

export function useRunAgentAnalysis(repositoryId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (scanId: string) => startAgentAnalysis(repositoryId, scanId),
    onSuccess: () =>
      invalidateRepositoryMonitoring(queryClient, repositoryId),
  });
}

export function useApproveMonitoredApis(repositoryId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (ids: string[]) => approveMonitoredApis(repositoryId, ids),
    onSuccess: () =>
      invalidateRepositoryMonitoring(queryClient, repositoryId),
  });
}

export function useMonitoredApiAction(repositoryId: string) {
  const queryClient = useQueryClient();
  const invalidate = () => invalidateRepositoryMonitoring(queryClient, repositoryId);
  return {
    approve: useMutation({
      mutationFn: (id: string) => approveMonitoredApi(repositoryId, id),
      onSuccess: invalidate,
    }),
    reject: useMutation({
      mutationFn: (id: string) => rejectMonitoredApi(repositoryId, id),
      onSuccess: invalidate,
    }),
    pause: useMutation({
      mutationFn: (id: string) => pauseMonitoredApi(repositoryId, id),
      onSuccess: invalidate,
    }),
    resume: useMutation({
      mutationFn: (id: string) => resumeMonitoredApi(repositoryId, id),
      onSuccess: invalidate,
    }),
    checkNow: useMutation({
      mutationFn: (id: string) => checkMonitoredApiNow(repositoryId, id),
      onSuccess: invalidate,
    }),
  };
}

export function useMonitorSourceActions(repositoryId: string) {
  const queryClient = useQueryClient();
  const invalidate = () => invalidateRepositoryMonitoring(queryClient, repositoryId);
  return {
    create: useMutation({
      mutationFn: ({
        monitoredApiId,
        payload,
      }: {
        monitoredApiId: string;
        payload: CreateMonitorSourceRequest;
      }) => createMonitorSource(repositoryId, monitoredApiId, payload),
      onSuccess: invalidate,
    }),
    update: useMutation({
      mutationFn: ({
        monitoredApiId,
        sourceId,
        payload,
      }: {
        monitoredApiId: string;
        sourceId: string;
        payload: UpdateMonitorSourceRequest;
      }) => updateMonitorSource(repositoryId, monitoredApiId, sourceId, payload),
      onSuccess: invalidate,
    }),
    remove: useMutation({
      mutationFn: ({
        monitoredApiId,
        sourceId,
      }: {
        monitoredApiId: string;
        sourceId: string;
      }) => deleteMonitorSource(repositoryId, monitoredApiId, sourceId),
      onSuccess: invalidate,
    }),
  };
}

export function useCreateChangePullRequest(repositoryId: string) {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (changeId: string) =>
      createPullRequestForChange(repositoryId, changeId),
    onSuccess: () =>
      invalidateRepositoryMonitoring(queryClient, repositoryId),
  });
}
