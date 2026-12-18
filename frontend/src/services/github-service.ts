import { apiClient } from "@/lib/api-client";
import type {
  GitHubInstallInitiateResponse,
  GitHubRepositoryListResponse,
} from "@/types/api";

/**
 * POST /api/v1/github/installation/initiate
 * Issues a single-use state and returns the GitHub App install URL.
 * The caller redirects the browser to that URL; GitHub then redirects
 * to the backend's setup-URL callback (GET /api/v1/github/callback),
 * which is not a frontend route.
 */
export async function initiateGitHubInstallation(): Promise<GitHubInstallInitiateResponse> {
  const { data } = await apiClient.post<GitHubInstallInitiateResponse>(
    "/github/installation/initiate",
  );
  return data;
}

export interface ListRepositoriesParams {
  page?: number;
  /** Backend allows 1-100, default 20. */
  perPage?: number;
}

/**
 * GET /api/v1/github/repositories
 * Sync-on-read: the backend refreshes repository metadata from GitHub
 * for the current user's installations, then returns a paginated page.
 */
export async function listRepositories(
  params: ListRepositoriesParams = {},
): Promise<GitHubRepositoryListResponse> {
  const { data } = await apiClient.get<GitHubRepositoryListResponse>(
    "/github/repositories",
    {
      params: {
        page: params.page ?? 1,
        per_page: params.perPage ?? 20,
      },
    },
  );
  return data;
}
