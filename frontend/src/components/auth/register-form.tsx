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
import { registerSchema, type RegisterFormValues } from "@/lib/validations/auth";
import { useAuth } from "@/providers/auth-provider";

export function RegisterForm() {
  const router = useRouter();
  const { register: registerAccount } = useAuth();
  const [serverError, setServerError] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<RegisterFormValues>({
    resolver: zodResolver(registerSchema),
    mode: "onBlur",
  });

  const onSubmit = async (values: RegisterFormValues) => {
    setServerError(null);
    try {
      await registerAccount({
        email: values.email.trim(),
        password: values.password,
      });
      // The backend does not issue a token on registration, so send the
      // user to sign in with a confirmation notice.
      router.replace("/login?registered=1");
    } catch (error) {
      if (error instanceof ApiError) {
        if (error.status === 409) {
          setError("email", { message: "An account with this email already exists." });
        } else {
          setServerError(error.message);
          for (const [field, message] of Object.entries(error.fieldErrors)) {
            if (field === "email" || field === "password") {
              setError(field, { message });
            }
          }
        }
      } else {
        setServerError("Could not create your account. Please try again.");
      }
    }
  };

  return (
    <form onSubmit={handleSubmit(onSubmit)} noValidate className="space-y-4">
      {serverError ? <ErrorAlert message={serverError} /> : null}

      <div className="space-y-2">
        <Label htmlFor="register-email">Email</Label>
        <Input
          id="register-email"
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
        <Label htmlFor="register-password">Password</Label>
        <PasswordInput
          id="register-password"
          placeholder="At least 8 characters"
          autoComplete="new-password"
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

      <div className="space-y-2">
        <Label htmlFor="register-confirm">Confirm password</Label>
        <PasswordInput
          id="register-confirm"
          placeholder="Repeat your password"
          autoComplete="new-password"
          className="rounded-xl transition-shadow focus-visible:border-violet-300 focus-visible:ring-2 focus-visible:ring-violet-400/40"
          aria-invalid={Boolean(errors.confirmPassword)}
          {...register("confirmPassword")}
        />
        {errors.confirmPassword ? (
          <p className="text-sm text-destructive" role="alert">
            {errors.confirmPassword.message}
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
            Creating account…
          </>
        ) : (
          "Create account"
        )}
      </Button>
    </form>
  );
}
