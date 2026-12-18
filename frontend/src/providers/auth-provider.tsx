"use client";

import {
  createContext,
  useCallback,
  useContext,
  useMemo,
  type ReactNode,
} from "react";

import { useQueryClient } from "@tanstack/react-query";
import { useRouter } from "next/navigation";

import { currentUserQueryKey, useCurrentUser } from "@/hooks/use-current-user";
import { login, logout, register } from "@/services/auth-service";
import type {
  LoginResponse,
  RegisterRequest,
  UserResponse,
} from "@/types/api";

interface AuthContextValue {
  user: UserResponse | null;
  isLoading: boolean;
  login: (email: string, password: string) => Promise<LoginResponse>;
  register: (payload: RegisterRequest) => Promise<UserResponse>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/**
 * Client-side auth state. The JWT itself never reaches the browser:
 * login sets an HttpOnly cookie via the BFF route, and this provider
 * only tracks the public user profile from GET /auth/me.
 */
export function AuthProvider({
  children,
  initialUser,
  enableUserFetch = true,
}: {
  children: ReactNode;
  initialUser?: UserResponse | null;
  /** Set false on login/register pages (no session to fetch yet). */
  enableUserFetch?: boolean;
}) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { data, isLoading } = useCurrentUser(initialUser ?? undefined, {
    enabled: enableUserFetch,
  });

  const loginAction = useCallback(
    async (email: string, password: string) => {
      const result = await login({ email, password });
      // Prime the profile cache so the dashboard renders immediately.
      await queryClient.invalidateQueries({ queryKey: currentUserQueryKey });
      return result;
    },
    [queryClient],
  );

  const registerAction = useCallback(
    async (payload: RegisterRequest) => register(payload),
    [],
  );

  const logoutAction = useCallback(async () => {
    await logout();
    queryClient.clear();
    router.replace("/login");
    router.refresh();
  }, [queryClient, router]);

  const value = useMemo<AuthContextValue>(
    () => ({
      user: data ?? null,
      isLoading,
      login: loginAction,
      register: registerAction,
      logout: logoutAction,
    }),
    [data, isLoading, loginAction, registerAction, logoutAction],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) {
    throw new Error("useAuth must be used within an AuthProvider");
  }
  return context;
}

/** Only accept same-origin absolute paths as post-login redirects. */
export function safeNextPath(next: string | undefined, fallback = "/dashboard"): string {
  if (!next) return fallback;
  if (!next.startsWith("/") || next.startsWith("//") || next.includes("\\")) {
    return fallback;
  }
  return next;
}
