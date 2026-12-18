"use client";

import { useState } from "react";

import { zodResolver } from "@hookform/resolvers/zod";
import { LoaderCircle } from "lucide-react";
import { useRouter } from "next/navigation";
import { useForm } from "react-hook-form";

import { PasswordInput } from "@/components/auth/password-input";
import { ErrorAlert } from "@/components/shared/error-alert";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError } from "@/lib/api-client";
import { loginSchema, type LoginFormValues } from "@/lib/validations/auth";
import { safeNextPath, useAuth } from "@/providers/auth-provider";

interface LoginFormProps {
  next?: string;
  /** Set when redirected here because the session expired. */
  reason?: string;
  /** Set after successful registration. */
  registered?: string;
}

export function LoginForm({ next, reason, registered }: LoginFormProps) {
  const router = useRouter();
  const { login } = useAuth();
  const [serverError, setServerError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<LoginFormValues>({
    resolver: zodResolver(loginSchema),
    mode: "onBlur",
  });

  const onSubmit = async (values: LoginFormValues) => {
    setServerError(null);
    try {
      await login(values.email.trim(), values.password);
      router.replace(safeNextPath(next));
      router.refresh();
    } catch (error) {
      if (error instanceof ApiError) {
        if (error.status === 401) {
          setServerError("Incorrect email or password.");
        } else {
          setServerError(error.message);
        }
        for (const [field, message] of Object.entries(error.fieldErrors)) {
          if (field === "email" || field === "password") {
            setError(field, { message });
          }
        }
      } else {
        setServerError("Could not sign you in. Please try again.");
      }
    }
  };

  return (
    <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-4">
      {reason === "expired" ? (
        <ErrorAlert
          title="Session expired"
          message="Your session has expired. Please sign in again."
        />
      ) : null}
      {registered ? (
        <div
          role="status"
          className="rounded-lg border bg-card px-3 py-2 text-sm text-foreground"
        >
          Account created. Sign in with your email and password.
        </div>
      ) : null}
      {serverError ? <ErrorAlert message={serverError} /> : null}

      <div className="space-y-2">
        <Label htmlFor="email">Email</Label>
        <Input
          id="email"
          type="email"
          autoComplete="email"
          placeholder="you@example.com"
          className="rounded-xl transition-shadow focus-visible:border-violet-300 focus-visible:ring-2 focus-visible:ring-violet-400/40"
          aria-invalid={Boolean(errors.email)}
          {...register("email")}
        />
        {errors.email ? (
          <p className="text-sm text-destructive" role="alert">
            {errors.email.message}
          </p>
        ) : null}
      </div>

      <div className="space-y-2">
        <Label htmlFor="password">Password</Label>
        <PasswordInput
          id="password"
          placeholder="Enter your password"
          className="rounded-xl transition-shadow focus-visible:border-violet-300 focus-visible:ring-2 focus-visible:ring-violet-400/40"
          aria-invalid={Boolean(errors.password)}
          {...register("password")}
        />
        {errors.password ? (
          <p className="text-sm text-destructive" role="alert">
            {errors.password.message}
          </p>
        ) : null}
      </div>

      <Button
        type="submit"
        className="w-full bg-gradient-to-r from-violet-600 via-fuchsia-500 to-pink-500 text-white shadow-lg shadow-pink-500/25 transition-transform hover:scale-[1.01] hover:opacity-95"
        disabled={isSubmitting}
      >
        {isSubmitting ? (
          <>
            <LoaderCircle className="animate-spin" aria-hidden />
            Signing in…
          </>
        ) : (
          "Sign in"
        )}
      </Button>
    </form>
  );
}
