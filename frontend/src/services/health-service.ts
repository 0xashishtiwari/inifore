import { apiClient } from "@/lib/api-client";
import type { HealthResponse } from "@/types/api";

/** GET /api/v1/health — public backend liveness check. */
export async function getHealth(): Promise<HealthResponse> {
  const { data } = await apiClient.get<HealthResponse>("/health");
  return data;
}
