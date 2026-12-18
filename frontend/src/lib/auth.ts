import { cookies } from "next/headers";

import { fetchBackend } from "@/lib/server/backend";
import type { UserResponse } from "@/types/api";

import { AUTH_COOKIE_NAME } from "@/lib/auth-cookie";

export { AUTH_COOKIE_NAME };

export function authCookieOptions(maxAgeSeconds: number): {
  httpOnly: true;
  sameSite: "lax";
  secure: boolean;
  path: "/";
  maxAge: number;
} {
  return {
    httpOnly: true,
    sameSite: "lax",
    // Require HTTPS outside local development.
    secure: process.env.NODE_ENV === "production",
    path: "/",
    maxAge: Math.max(0, Math.floor(maxAgeSeconds)),
  };
}

export async function getAccessTokenFromCookie(): Promise<string | null> {
  const cookieStore = await cookies();
  return cookieStore.get(AUTH_COOKIE_NAME)?.value ?? null;
}

/**
 * Resolve the current user server-side by calling the backend's
 * GET /api/v1/auth/me with the cookie's JWT. Returns null when there
 * is no cookie or the backend rejects it (expired/invalid token, or
 * the backend is unreachable — the API client surfaces that later).
 */
export async function getCurrentUserServer(): Promise<UserResponse | null> {
  const token = await getAccessTokenFromCookie();
  if (!token) return null;

  try {
    const result = await fetchBackend("/api/v1/auth/me", {
      method: "GET",
      authorization: `Bearer ${token}`,
    });
    if (result.status !== 200) return null;
    return JSON.parse(result.bodyText) as UserResponse;
  } catch {
    return null;
  }
}
