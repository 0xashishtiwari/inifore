"use client";

import Link from "next/link";

import { useQuery } from "@tanstack/react-query";
import {
  CircleCheck,
  CircleX,
  HeartPulse,
  LogOut,
  Plug,
  RefreshCw,
  ShieldCheck,
  User,
} from "lucide-react";

import { Reveal } from "@/components/shared/reveal";

import { LogoutButton } from "@/components/layout/logout-button";
import { GithubIcon } from "@/components/ui/github-icon";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { formatDateTime } from "@/lib/format";
import { getHealth } from "@/services/health-service";
import { useAuth } from "@/providers/auth-provider";

function DetailRow({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1 border-b py-3 last:border-0 sm:flex-row sm:items-center sm:justify-between">
      <dt className="text-sm text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium sm:text-right">{children}</dd>
    </div>
  );
}

export function AccountSettings() {
  const { user, isLoading } = useAuth();

  const healthQuery = useQuery({
    queryKey: ["health"],
    queryFn: getHealth,
    staleTime: 30_000,
  });

  if (isLoading) {
    return (
      <div className="space-y-4" aria-label="Loading settings">
        <Skeleton className="h-48 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }

  if (!user) {
    return (
      <Card>
        <CardContent className="py-8 text-sm text-muted-foreground">
          Your profile could not be loaded.{" "}
          <Link href="/login" className="font-medium text-foreground underline-offset-4 hover:underline">
            Sign in again
          </Link>
        </CardContent>
      </Card>
    );
  }

  const healthOk = healthQuery.isSuccess;
  const checkedAt = healthQuery.dataUpdatedAt
    ? formatDateTime(new Date(healthQuery.dataUpdatedAt).toISOString())
    : "—";

  return (
    <div className="max-w-3xl space-y-4">
      <Reveal>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2.5 text-base">
            <span className="flex size-8 items-center justify-center rounded-lg bg-violet-100 text-violet-700 dark:bg-violet-500/15 dark:text-violet-300">
              <User className="size-4" aria-hidden />
            </span>
            Profile
          </CardTitle>
          <p className="text-sm text-muted-foreground">
            Provided by the backend account record (GET /auth/me). Profile
            editing is not supported by the backend yet.
          </p>
        </CardHeader>
        <CardContent>
          <dl>
            <DetailRow label="Email">{user.email}</DetailRow>
            <DetailRow label="User ID">
              <span className="font-mono text-xs break-all">{user.id}</span>
            </DetailRow>
            <DetailRow label="Member since">{formatDateTime(user.created_at)}</DetailRow>
            <DetailRow label="Last updated">{formatDateTime(user.updated_at)}</DetailRow>
          </dl>
        </CardContent>
      </Card>
      </Reveal>

      <Reveal delay={80}>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2.5 text-base">
            <span className="flex size-8 items-center justify-center rounded-lg bg-pink-100 text-pink-700 dark:bg-pink-500/15 dark:text-pink-300">
              <ShieldCheck className="size-4" aria-hidden />
            </span>
            Session &amp; security
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-sm text-muted-foreground">
            You are signed in with a short-lived access token issued by the
            backend. The token is held in an HttpOnly cookie by this app and
            is never stored in your browser&apos;s local storage. There is no
            refresh-token or password-change endpoint yet, so an expired
            session simply requires signing in again.
          </p>
          <p className="text-sm text-muted-foreground">
            <span className="font-medium text-foreground">Password changes are not available yet</span>{" "}
            — the backend exposes no endpoint for them.
          </p>
        </CardContent>
      </Card>
      </Reveal>

      <Reveal delay={160}>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2.5 text-base">
            <span className="flex size-8 items-center justify-center rounded-lg bg-foreground text-background">
              <GithubIcon className="size-4" />
            </span>
            GitHub connection
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-sm text-muted-foreground">
            Manage the GitHub App installation from the integrations page.
            The backend does not expose an endpoint listing connected
            installations, so connection status is verified through your
            synchronized repositories.
          </p>
          <Button render={<Link href="/dashboard/integrations" />}>
            <Plug aria-hidden />
            Open GitHub integrations
          </Button>
        </CardContent>
      </Card>
      </Reveal>

      <Reveal delay={240}>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2.5 text-base">
            <span className="flex size-8 items-center justify-center rounded-lg bg-emerald-100 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300">
              <HeartPulse className="size-4" aria-hidden />
            </span>
            Backend status
          </CardTitle>
        </CardHeader>
        <CardContent>
          {healthQuery.isPending ? (
            <Skeleton className="h-6 w-48" />
          ) : (
            <div className="flex flex-wrap items-center gap-x-4 gap-y-2">
              {healthOk ? (
                <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300">
                  <CircleCheck aria-hidden />
                  API healthy
                </Badge>
              ) : (
                <Badge variant="destructive">
                  <CircleX aria-hidden />
                  API unreachable
                </Badge>
              )}
              <span className="text-sm text-muted-foreground">
                {healthOk
                  ? `${healthQuery.data.service} · checked ${checkedAt}`
                  : "Check that the backend is running, then retry."}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                className="ml-auto"
                onClick={() => healthQuery.refetch()}
                disabled={healthQuery.isFetching}
              >
                <RefreshCw aria-hidden />
                Recheck
              </Button>
            </div>
          )}
        </CardContent>
      </Card>
      </Reveal>

      <Reveal delay={320}>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2.5 text-base">
            <span className="flex size-8 items-center justify-center rounded-lg bg-rose-100 text-rose-700 dark:bg-rose-500/15 dark:text-rose-300">
              <LogOut className="size-4" aria-hidden />
            </span>
            Sign out
          </CardTitle>
          <p className="text-sm text-muted-foreground">
            Signing out removes the session cookie from this browser. It does
            not disconnect GitHub.
          </p>
        </CardHeader>
        <CardContent>
          <LogoutButton />
        </CardContent>
      </Card>
      </Reveal>
    </div>
  );
}
