import axios, { AxiosError } from "axios";

import type { FastApiErrorBody, FastApiValidationItem } from "@/types/api";

/** Normalized error thrown by every service call. */
export class ApiError extends Error {
  readonly status: number;
  readonly fieldErrors: Record<string, string>;

  constructor(
    message: string,
    status: number,
    fieldErrors: Record<string, string> = {},
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.fieldErrors = fieldErrors;
  }
}

const SENSITIVE_PATHS = ["/login", "/register"];

function isValidationItem(value: unknown): value is FastApiValidationItem {
  return typeof value === "object" && value !== null;
}

function friendlyMessage(status: number, body: FastApiErrorBody | undefined): string {
  const detail = body?.detail;

  if (Array.isArray(detail)) {
    // FastAPI 422: [{loc: ["body", "email"], msg: "..."}, ...]
    const messages = detail
      .map((item) => item.msg)
      .filter((msg): msg is string => typeof msg === "string" && msg.length > 0);
    if (messages.length > 0) return messages.join(". ");
    return "Please check the highlighted fields and try again.";
  }
  if (typeof detail === "string" && detail.length > 0) return detail;

  switch (status) {
    case 401:
      return "Your session has expired. Please sign in again.";
    case 403:
      return "You do not have permission to do that.";
    case 404:
      return "The requested resource was not found.";
    case 409:
      return "That conflicts with existing data.";
    case 422:
      return "Please check the highlighted fields and try again.";
    case 429:
      return "Too many requests. Please wait a moment and retry.";
    case 502:
      return "The API could not complete that request. Please try again.";
    case 503:
      return "A required service is not configured or unavailable.";
    case 500:
      return "Something went wrong on the server. Please try again.";
    default:
      return "Something went wrong. Please try again.";
  }
}

function fieldErrorsFrom(body: FastApiErrorBody | undefined): Record<string, string> {
  const errors: Record<string, string> = {};
  const detail = body?.detail;
  if (!Array.isArray(detail)) return errors;

  for (const item of detail) {
    if (!isValidationItem(item) || !item.loc || typeof item.msg !== "string") continue;
    // Strip the leading "body" segment FastAPI adds for JSON payloads.
    const fieldPath = item.loc[0] === "body" ? item.loc.slice(1) : item.loc;
    const field = fieldPath.map(String).join(".");
    if (field && !(field in errors)) errors[field] = item.msg;
  }
  return errors;
}

function redirectToLoginOnExpiry(): void {
  if (typeof window === "undefined") return;
  const { pathname, search } = window.location;
  if (SENSITIVE_PATHS.some((path) => pathname.startsWith(path))) return;

  const next = `${pathname}${search}`;
  const target = next.startsWith("/dashboard")
    ? `/login?next=${encodeURIComponent(next)}&reason=expired`
    : "/login?reason=expired";
  window.location.assign(target);
}

/**
 * Browser API client. It talks to the Next.js BFF route handlers mounted
 * at /api/v1 (same origin), which proxy to the FastAPI backend and attach
 * the JWT from an HttpOnly cookie. The token is never exposed to JS.
 */
export const apiClient = axios.create({
  baseURL: "/api/v1",
  headers: { "Content-Type": "application/json" },
  timeout: 30_000,
});

apiClient.interceptors.response.use(
  (response) => response,
  (error: AxiosError<FastApiErrorBody>) => {
    const url = error.config?.url ?? "";

    if (!error.response) {
      // No response at all: network failure or BFF/backend unreachable.
      return Promise.reject(
        new ApiError(
          "Could not reach the server. Check that the API is running and try again.",
          0,
        ),
      );
    }

    const { status, data } = error.response;
    const isLoginAttempt = url.includes("/auth/login");

    if (status === 401 && !isLoginAttempt) {
      redirectToLoginOnExpiry();
    }

    return Promise.reject(
      new ApiError(friendlyMessage(status, data), status, fieldErrorsFrom(data)),
    );
  },
);
