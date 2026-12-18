import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { authCookieOptions } from "@/lib/auth";
import { AUTH_COOKIE_NAME } from "@/lib/auth-cookie";
import { fetchBackend, jsonResponse } from "@/lib/server/backend";
import type { LoginResponse, TokenResponse } from "@/types/api";

/**
 * Backend-for-frontend proxy for the implemented FastAPI v1 endpoints.
 *
 * The browser calls this same-origin route; the JWT lives in an
 * HttpOnly cookie and is attached here, server-side. This means:
 *  - tokens are never readable by client JavaScript (no localStorage),
 *  - the browser never makes cross-origin calls, so the backend does
 *    not need CORS enabled for the frontend to work.
 *
 * Only endpoints that actually exist in the backend are proxied.
 */

type RouteContext = { params: Promise<{ path: string[] }> };

const PROXIED = new Set([
  "auth/register",
  "auth/login",
  "auth/me",
  "github/installation/initiate",
  "github/repositories",
  "health",
]);

const PROTECTED = new Set([
  "auth/me",
  "github/installation/initiate",
  "github/repositories",
]);

const UUID_SEGMENT =
  "[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}";

/** Repository import routes (method-pinned mirrors of the backend). */
const IMPORT_ROUTES: Array<{ pattern: RegExp; method: string }> = [
  { pattern: new RegExp(`^github/repositories/${UUID_SEGMENT}/imports$`), method: "POST" },
  {
    pattern: new RegExp(`^github/repositories/${UUID_SEGMENT}/imports/latest$`),
    method: "GET",
  },
  {
    pattern: new RegExp(
      `^github/repositories/${UUID_SEGMENT}/imports/${UUID_SEGMENT}$`,
    ),
    method: "GET",
  },
];

/**
 * Repository scan routes (method-pinned mirrors of the backend).
 * Covers the nested …/github/repositories/{id}/scans… surface, the
 * /repositories/{id}/scans alias, and the top-level /scans/{id} +
 * /findings/{id} lookups—all authenticated and ownership-checked
 * server-side by the backend.
 */
const SCAN_ROUTES: Array<{ pattern: RegExp; method: string }> = (() => {
  const routes: Array<{ pattern: RegExp; method: string }> = [];
  for (const prefix of ["github/repositories", "repositories"]) {
    const base = `${prefix}/${UUID_SEGMENT}/scans`;
    routes.push(
      { pattern: new RegExp(`^${base}$`), method: "POST" },
      { pattern: new RegExp(`^${base}$`), method: "GET" },
      { pattern: new RegExp(`^${base}/latest$`), method: "GET" },
      { pattern: new RegExp(`^${base}/${UUID_SEGMENT}$`), method: "GET" },
      { pattern: new RegExp(`^${base}/${UUID_SEGMENT}/summary$`), method: "GET" },
      { pattern: new RegExp(`^${base}/${UUID_SEGMENT}/report$`), method: "GET" },
      { pattern: new RegExp(`^${base}/${UUID_SEGMENT}/findings$`), method: "GET" },
      {
        pattern: new RegExp(`^${base}/${UUID_SEGMENT}/findings/${UUID_SEGMENT}$`),
        method: "GET",
      },
      { pattern: new RegExp(`^${prefix}/${UUID_SEGMENT}/findings$`), method: "GET" },
    );
  }
  routes.push(
    { pattern: new RegExp(`^scans/${UUID_SEGMENT}$`), method: "GET" },
    { pattern: new RegExp(`^scans/${UUID_SEGMENT}/summary$`), method: "GET" },
    { pattern: new RegExp(`^scans/${UUID_SEGMENT}/findings$`), method: "GET" },
    { pattern: new RegExp(`^findings/${UUID_SEGMENT}$`), method: "GET" },
  );
  return routes;
})();

function isProtectedRoute(route: string): boolean {
  return (
    PROTECTED.has(route) ||
    IMPORT_ROUTES.some(({ pattern }) => pattern.test(route)) ||
    SCAN_ROUTES.some(({ pattern }) => pattern.test(route))
  );
}

function isAllowedRoute(route: string, method: string): boolean {
  if (PROXIED.has(route)) return true;
  return [...IMPORT_ROUTES, ...SCAN_ROUTES].some(
    ({ pattern, method: allowed }) => pattern.test(route) && method === allowed,
  );
}

async function handle(
  request: Request,
  context: RouteContext,
): Promise<Response> {
  const { path } = await context.params;
  const route = path.join("/");

  if (!isAllowedRoute(route, request.method)) {
    return jsonResponse(404, { detail: "Not found" });
  }

  const cookieStore = await cookies();
  const token = cookieStore.get(AUTH_COOKIE_NAME)?.value ?? null;

  if (isProtectedRoute(route) && !token) {
    return jsonResponse(401, { detail: "Not authenticated" });
  }

  const url = new URL(request.url);
  const backendPath = `/api/v1/${route}${url.search}`;
  const hasBody = request.method === "POST" || request.method === "PUT" || request.method === "PATCH";
  const body = hasBody ? await request.text() : null;

  let backend;
  try {
    backend = await fetchBackend(backendPath, {
      method: request.method,
      body: body && body.length > 0 ? body : null,
      contentType: request.headers.get("content-type"),
      authorization: token ? `Bearer ${token}` : null,
    });
  } catch {
    return jsonResponse(502, {
      detail: "Could not reach the API server. Is the backend running?",
    });
  }

  // Login: swap the backend JWT for an HttpOnly cookie and return only
  // non-sensitive fields to the browser.
  if (route === "auth/login" && backend.status === 200) {
    let tokens: TokenResponse;
    try {
      tokens = JSON.parse(backend.bodyText) as TokenResponse;
    } catch {
      return jsonResponse(502, { detail: "Unexpected response from the API server." });
    }

    cookieStore.set(
      AUTH_COOKIE_NAME,
      tokens.access_token,
      authCookieOptions(tokens.expires_in),
    );

    const payload: LoginResponse = {
      token_type: tokens.token_type,
      expires_in: tokens.expires_in,
    };
    return NextResponse.json(payload, { status: 200 });
  }

  // A 401 from the backend means the stored JWT expired or is invalid:
  // drop the cookie so the next navigation goes straight to /login.
  if (backend.status === 401 && isProtectedRoute(route)) {
    cookieStore.delete(AUTH_COOKIE_NAME);
  }

  const headers = new Headers({ "Content-Type": "application/json" });
  if (backend.retryAfter) headers.set("Retry-After", backend.retryAfter);

  return new Response(backend.bodyText, { status: backend.status, headers });
}

export const GET = handle;
export const POST = handle;
export const PUT = handle;
export const PATCH = handle;
export const DELETE = handle;
