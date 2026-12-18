"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import {
  getLatestRepositoryImport,
  getRepositoryImport,
  startRepositoryImport,
} from "@/services/repository-import-service";
import { ApiError } from "@/lib/api-client";
import type {
  RepositoryImportResponse,
  RepositoryImportStatus,
} from "@/types/api";

export const ACTIVE_IMPORT_STATUSES: RepositoryImportStatus[] = [
  "PENDING",
  "PROCESSING",
];

export function isActiveImportStatus(
  status: RepositoryImportStatus | undefined,
): boolean {
  return status !== undefined && ACTIVE_IMPORT_STATUSES.includes(status);
}

export const latestImportQueryKey = (repositoryId: string) =>
  ["github", "repositories", repositoryId, "imports", "latest"] as const;

export const importStatusQueryKey = (repositoryId: string, importId: string) =>
  ["github", "repositories", repositoryId, "imports", importId] as const;

/**
 * Latest COMPLETED import for a repository.
 * Resolves to null when the backend has none yet (404 is the API's
 * "no successful import" signal, not an error to surface).
 */
export function useLatestRepositoryImport(repositoryId: string) {
  return useQuery<RepositoryImportResponse | null>({
    queryKey: latestImportQueryKey(repositoryId),
    queryFn: async () => {
      try {
        return await getLatestRepositoryImport(repositoryId);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) return null;
        throw error;
      }
    },
    enabled: Boolean(repositoryId),
  });
}

/** Poll one import job while it is PENDING/PROCESSING (3s interval). */
export function useRepositoryImportStatus(
  repositoryId: string,
  importId: string | null,
) {
  return useQuery<RepositoryImportResponse>({
    queryKey: importStatusQueryKey(repositoryId, importId ?? ""),
    queryFn: () => getRepositoryImport(repositoryId, importId as string),
    enabled: Boolean(repositoryId && importId),
    refetchInterval: (query) => {
      const status = query.state.data?.status;
      return isActiveImportStatus(status) ? 3_000 : false;
    },
  });
}

/** Start an import; invalidates the "latest" view on success. */
export function useStartRepositoryImport(repositoryId: string) {
  const queryClient = useQueryClient();

  return useMutation({
    mutationFn: (branch?: string | null) =>
      startRepositoryImport(repositoryId, branch),
    onSuccess: () => {
      void queryClient.invalidateQueries({
        queryKey: latestImportQueryKey(repositoryId),
      });
    },
  });
}
