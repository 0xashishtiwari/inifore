import { Suspense } from "react";

import type { Metadata } from "next";
import Link from "next/link";

import { KeyRound } from "lucide-react";

import { LoginForm } from "@/components/auth/login-form";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "Sign in" };

function firstParam(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

async function LoginCard(props: PageProps<"/login">) {
  const searchParams = await props.searchParams;
  const next = firstParam(searchParams.next);
  const reason = firstParam(searchParams.reason);
  const registered = firstParam(searchParams.registered);

  return (
    <Card className="animate-page-enter rounded-[1.75rem] border-t-4 border-t-pink-400 shadow-[0_24px_60px_-20px_rgb(120_50_180/0.35)] ring-1 ring-foreground/10">
      <CardHeader>
        <span className="mb-2 flex size-11 items-center justify-center rounded-2xl bg-gradient-to-br from-violet-600 via-pink-500 to-amber-400 text-white shadow-lg shadow-pink-500/30">
          <KeyRound className="size-5" aria-hidden />
        </span>
        <CardTitle className="text-xl">Welcome back</CardTitle>
        <CardDescription>Sign in to your account to continue.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <LoginForm next={next} reason={reason} registered={registered} />
        <p className="text-sm text-center text-muted-foreground">
          Don&apos;t have an account?{" "}
          <Link href="/register" className="font-medium text-foreground underline-offset-4 hover:underline">
            Create one
          </Link>
        </p>
      </CardContent>
    </Card>
  );
}

export default function LoginPage(props: PageProps<"/login">) {
  return (
    <Suspense
      fallback={
        <Card>
          <CardHeader>
            <CardTitle className="text-xl">Welcome back</CardTitle>
            <CardDescription>Sign in to your account to continue.</CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
          </CardContent>
        </Card>
      }
    >
      <LoginCard {...props} />
    </Suspense>
  );
}
