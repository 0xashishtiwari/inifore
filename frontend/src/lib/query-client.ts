import { QueryClient } from "@tanstack/react-query";

import { ApiError } from "@/lib/api-client";

/** Shared QueryClient factory (a fresh client per server request). */
export function makeQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 30_000,
        gcTime: 5 * 60_000,
        refetchOnWindowFocus: false,
        retry: (failureCount, error) => {
          // Retrying 4xx responses (bad credentials, validation, GitHub
          // not configured, ...) cannot succeed; only retry transient
          // network/server failures, and only briefly.
          if (error instanceof ApiError) {
            if (error.status === 0 || error.status >= 500) return failureCount < 2;
            if (error.status === 429) return failureCount < 1;
            return false;
          }
          return failureCount < 2;
        },
      },
      mutations: {
        retry: false,
      },
    },
  });
}
