import { apiClient } from "@/lib/api-client";
import type {
  RepositoryImportResponse,
  StartRepositoryImportRequest,
} from "@/types/api";

/**
 * Repository import endpoints (backend Step 4):
 * - POST /github/repositories/{id}/imports          -> 202 new job, 200 active duplicate
 * - GET  /github/repositories/{id}/imports/latest   -> latest COMPLETED import (404 if none)
 * - GET  /github/repositories/{id}/imports/{jobId}  -> one job's status
 *
 * Cloning runs in a Celery worker; these calls only start/poll the job.
 */

function importsBase(repositoryId: string): string {
  return `/github/repositories/${repositoryId}/imports`;
}

export async function startRepositoryImport(
  repositoryId: string,
  branch?: string | null,
): Promise<RepositoryImportResponse> {
  const payload: StartRepositoryImportRequest = {
    branch: branch && branch.trim().length > 0 ? branch.trim() : null,
  };
  const { data } = await apiClient.post<RepositoryImportResponse>(
    importsBase(repositoryId),
    payload,
  );
  return data;
}

export async function getRepositoryImport(
  repositoryId: string,
  importId: string,
): Promise<RepositoryImportResponse> {
  const { data } = await apiClient.get<RepositoryImportResponse>(
    `${importsBase(repositoryId)}/${importId}`,
  );
  return data;
}

export async function getLatestRepositoryImport(
  repositoryId: string,
): Promise<RepositoryImportResponse> {
  const { data } = await apiClient.get<RepositoryImportResponse>(
    `${importsBase(repositoryId)}/latest`,
  );
  return data;
}
