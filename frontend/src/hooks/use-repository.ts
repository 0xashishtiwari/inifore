"use client";

import { useQuery } from "@tanstack/react-query";

import { listRepositories } from "@/services/github-service";
import type { GitHubRepositoryResponse } from "@/types/api";

/**
 * The backend has no GET /repositories/{id} endpoint, so a single
 * repository is resolved by paging through the list endpoint
 * (100 per page) until the id is found. Returns null when the id is
 * not among the current user's accessible repositories.
 */
async function findRepository(id: string): Promise<GitHubRepositoryResponse | null> {
  let page = 1;
  // Pages are bounded by the backend metadata; the loop always
  // terminates because page eventually exceeds total_pages.
  for (;;) {
    const result = await listRepositories({ page, perPage: 100 });
    const found = result.items.find((repository) => repository.id === id);
    if (found) return found;
    if (page >= result.total_pages) return null;
    page += 1;
  }
}

export function useRepository(id: string) {
  return useQuery<GitHubRepositoryResponse | null>({
    queryKey: ["github", "repositories", "detail", id],
    queryFn: () => findRepository(id),
    enabled: Boolean(id),
  });
}
