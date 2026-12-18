import { apiClient } from "@/lib/api-client";
import type {
  LoginRequest,
  LoginResponse,
  RegisterRequest,
  UserResponse,
} from "@/types/api";

/** POST /api/v1/auth/register — creates an account, does not log in. */
export async function register(payload: RegisterRequest): Promise<UserResponse> {
  const { data } = await apiClient.post<UserResponse>("/auth/register", payload);
  return data;
}

/**
 * POST /api/v1/auth/login — the BFF route exchanges the backend JWT
 * for an HttpOnly cookie; the token never reaches the browser.
 */
export async function login(payload: LoginRequest): Promise<LoginResponse> {
  const { data } = await apiClient.post<LoginResponse>("/auth/login", payload);
  return data;
}

/** GET /api/v1/auth/me — current user from the session cookie. */
export async function getMe(): Promise<UserResponse> {
  const { data } = await apiClient.get<UserResponse>("/auth/me");
  return data;
}

/**
 * POST /api/auth/logout — BFF-only route (the backend has no logout
 * endpoint for stateless JWTs) that deletes the session cookie.
 */
export async function logout(): Promise<void> {
  const response = await fetch("/api/auth/logout", { method: "POST" });
  if (!response.ok) {
    throw new Error("Logout failed");
  }
}
