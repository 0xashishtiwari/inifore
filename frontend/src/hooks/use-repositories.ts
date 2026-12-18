"use client";

import { useQuery } from "@tanstack/react-query";

import {
  listRepositories,
  type ListRepositoriesParams,
} from "@/services/github-service";

export const repositoriesQueryKey = (params: ListRepositoriesParams) =>
  ["github", "repositories", params.page ?? 1, params.perPage ?? 20] as const;

/**
 * Repositories for the current user (GET /api/v1/github/repositories).
 * The backend syncs from GitHub on every fetch, so this query is the
 * "sync" action as well — callers use refetch()/invalidateQueries to
 * re-sync.
 */
export function useRepositories(params: ListRepositoriesParams = {}) {
  return useQuery({
    queryKey: repositoriesQueryKey(params),
    queryFn: () => listRepositories(params),
  });
}
