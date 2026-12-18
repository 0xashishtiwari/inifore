import type { Metadata } from "next";
import Link from "next/link";

import { Sparkles } from "lucide-react";

import { RegisterForm } from "@/components/auth/register-form";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";

export const metadata: Metadata = { title: "Create account" };

export default function RegisterPage() {
  return (
    <Card className="animate-page-enter rounded-[1.75rem] border-t-4 border-t-violet-400 shadow-[0_24px_60px_-20px_rgb(120_50_180/0.35)] ring-1 ring-foreground/10">
      <CardHeader>
        <span className="mb-2 flex size-11 items-center justify-center rounded-2xl bg-gradient-to-br from-violet-600 via-pink-500 to-amber-400 text-white shadow-lg shadow-pink-500/30">
          <Sparkles className="size-5" aria-hidden />
        </span>
        <CardTitle className="text-xl">Create your account</CardTitle>
        <CardDescription>
          Register with an email and password. You&apos;ll connect GitHub
          after signing in.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <RegisterForm />
        <p className="text-center text-sm text-muted-foreground">
          Already have an account?{" "}
          <Link href="/login" className="font-medium text-foreground underline-offset-4 hover:underline">
            Sign in
          </Link>
        </p>
      </CardContent>
    </Card>
  );
}
