"use client";

import { useQuery } from "@tanstack/react-query";

import { getMe } from "@/services/auth-service";
import type { UserResponse } from "@/types/api";

export const currentUserQueryKey = ["auth", "me"] as const;

/**
 * Current authenticated user (GET /api/v1/auth/me).
 * Pass `enabled: false` on unauthenticated pages (login/register) so we
 * don't fire a doomed /me request — and its console 401 — on load.
 */
export function useCurrentUser(
  initialUser?: UserResponse | null,
  options?: { enabled?: boolean },
) {
  return useQuery<UserResponse>({
    queryKey: currentUserQueryKey,
    queryFn: getMe,
    initialData: initialUser ?? undefined,
    enabled: options?.enabled ?? true,
    staleTime: 60_000,
  });
}
