/**
 * Server-only helpers for talking to the FastAPI backend.
 * Imported exclusively from Route Handlers and Server Components —
 * never from client code. `API_BASE_URL` has no NEXT_PUBLIC_ prefix,
 * so it is never exposed to the browser.
 */

export function getApiBaseUrl(): string {
  const value = process.env.API_BASE_URL?.trim();
  return (value && value.length > 0 ? value : "http://127.0.0.1:8000").replace(
    /\/+$/,
    "",
  );
}

export function backendUrl(path: string): string {
  const normalized = path.startsWith("/") ? path : `/${path}`;
  return `${getApiBaseUrl()}${normalized}`;
}

export interface BackendResponse {
  status: number;
  bodyText: string;
  retryAfter: string | null;
}

/**
 * Forward a request to the backend. Returns the raw body so route
 * handlers can pass status/headers through unchanged. Throws when the
 * backend is unreachable (callers turn that into a 502).
 */
export async function fetchBackend(
  path: string,
  init: {
    method: string;
    body?: string | null;
    contentType?: string | null;
    authorization?: string | null;
  },
): Promise<BackendResponse> {
  const headers = new Headers();
  if (init.body) headers.set("Content-Type", init.contentType ?? "application/json");
  if (init.authorization) headers.set("Authorization", init.authorization);

  const response = await fetch(backendUrl(path), {
    method: init.method,
    headers,
    body: init.body ?? undefined,
    cache: "no-store",
  });

  return {
    status: response.status,
    bodyText: await response.text(),
    retryAfter: response.headers.get("retry-after"),
  };
}

export function jsonResponse(status: number, payload: unknown): Response {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
