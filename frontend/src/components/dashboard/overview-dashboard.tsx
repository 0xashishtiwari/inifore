"use client";

import { useState, type FormEvent } from "react";

import Link from "next/link";
import { useRouter } from "next/navigation";

import { ArrowRight, FolderGit2, Globe, Lock, Plug, Radar, Search } from "lucide-react";
import type { LucideIcon } from "lucide-react";

import { AnimatedNumber } from "@/components/shared/animated-number";
import { ErrorAlert } from "@/components/shared/error-alert";
import { Reveal } from "@/components/shared/reveal";
import { RepositoryCard } from "@/components/repositories/repository-card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useMonitoringSummary } from "@/hooks/use-monitoring";
import { useRepositories } from "@/hooks/use-repositories";
import { ApiError } from "@/lib/api-client";
import { cn } from "@/lib/utils";
import { useAuth } from "@/providers/auth-provider";
import type { GitHubRepositoryResponse } from "@/types/api";

function greetingFor(email: string): string {
  const name = email.split("@")[0]?.split(/[._-]+/).filter(Boolean)[0];
  return name ?? "there";
}

function StatCell({
  label,
  value,
  hint,
  pending,
  icon: Icon,
  tileClass,
  gradientClass,
}: {
  label: string;
  value: React.ReactNode;
  hint: string;
  pending?: boolean;
  icon: LucideIcon;
  tileClass: string;
  gradientClass: string;
}) {
  return (
    <div className="group relative overflow-hidden bg-card px-6 py-5 transition-colors hover:bg-muted/40">
      <span
        aria-hidden
        className={`absolute inset-x-0 top-0 h-1 bg-gradient-to-r ${gradientClass}`}
      />
      <span
        className={`flex size-9 items-center justify-center rounded-xl transition-transform duration-300 group-hover:scale-110 group-hover:-rotate-6 ${tileClass}`}
      >
        <Icon className="size-4.5" aria-hidden />
      </span>
      <p className="mt-3 text-xs font-bold tracking-wide text-muted-foreground uppercase">
        {label}
      </p>
      {pending ? (
        <Skeleton className="mt-2 h-8 w-16" />
      ) : (
        <p className="mt-1 text-3xl font-semibold tracking-tight">{value}</p>
      )}
      <p className="mt-1 text-xs text-muted-foreground">{hint}</p>
    </div>
  );
}

export function OverviewDashboard() {
  const router = useRouter();
  const { user } = useAuth();
  const [search, setSearch] = useState("");
  const repositoriesQuery = useRepositories({ page: 1, perPage: 100 });
  const monitoringSummaryQuery = useMonitoringSummary();
  const monitoringSummary = monitoringSummaryQuery.data;
  const data = repositoriesQuery.data;
  const error = repositoriesQuery.error;

  const privateCount = data?.items.filter((repo) => repo.is_private).length;
  const publicCount = data ? data.items.length - (privateCount ?? 0) : undefined;
  const beyondPage = data !== undefined && data.total > data.items.length;

  const recentlyUpdated: GitHubRepositoryResponse[] = data
    ? [...data.items]
        .sort((a, b) =>
          (b.github_updated_at ?? "").localeCompare(a.github_updated_at ?? ""),
        )
        .slice(0, 6)
    : [];

  const handleSearch = (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const query = search.trim();
    router.push(
      query
        ? `/dashboard/repositories?q=${encodeURIComponent(query)}`
        : "/dashboard/repositories",
    );
  };

  return (
    <div className="space-y-10">
      <section>
        <h1 className="text-4xl font-semibold tracking-tight text-balance sm:text-[2.75rem] sm:leading-[1.1]">
          Welcome back,{" "}
          <span className="landing-gradient-text bg-gradient-to-r from-violet-600 via-pink-500 to-amber-500 bg-clip-text text-transparent">
            {user ? greetingFor(user.email) : "there"}
          </span>
        </h1>
        <p className="mt-3 max-w-xl text-base text-muted-foreground text-pretty sm:text-lg">
          Your connected repositories, imports, and what the platform can
          track for your account — all in one place.
        </p>

        <form
          onSubmit={handleSearch}
          role="search"
          className="relative mt-7 max-w-xl"
        >
          <Search
            className="pointer-events-none absolute top-1/2 left-4.5 size-5 -translate-y-1/2 text-muted-foreground"
            aria-hidden
          />
          <Input
            type="search"
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search your repositories…"
            aria-label="Search repositories"
            className="h-12 rounded-full bg-card pr-4 pl-12 text-base shadow-[0_1px_2px_rgb(60_30_100/0.05),0_12px_30px_-12px_rgb(120_50_180/0.25)] ring-1 ring-border transition-shadow focus-visible:border-violet-300 focus-visible:ring-2 focus-visible:ring-violet-400/50"
          />
        </form>

        <div className="mt-5 flex flex-wrap gap-2">
          <Button
            size="lg"
            className="bg-gradient-to-r from-violet-600 via-fuchsia-500 to-pink-500 text-white shadow-lg shadow-pink-500/25 transition-transform hover:scale-[1.03] hover:opacity-95"
            render={<Link href="/dashboard/integrations" />}
          >
            <Plug aria-hidden />
            Connect GitHub
          </Button>
          <Button
            size="lg"
            variant="outline"
            className="bg-card"
            render={<Link href="/dashboard/repositories" />}
          >
            Browse repositories
            <ArrowRight aria-hidden />
          </Button>
        </div>
      </section>

      {error instanceof ApiError ? (
        <ErrorAlert title="Repositories unavailable" message={error.message} />
      ) : null}

      <section
        aria-label="Summary"
        className="grid grid-cols-2 gap-px overflow-hidden rounded-3xl bg-border ring-1 ring-border lg:grid-cols-4"
      >
        <StatCell
          label="Repositories"
          icon={FolderGit2}
          tileClass="bg-violet-100 text-violet-700 dark:bg-violet-500/15 dark:text-violet-300"
          gradientClass="from-violet-500 to-pink-500"
          value={data ? <AnimatedNumber value={data.total} /> : "—"}
          hint="Synced from your GitHub installations"
          pending={repositoriesQuery.isPending}
        />
        <StatCell
          label="Private"
          icon={Lock}
          tileClass="bg-pink-100 text-pink-700 dark:bg-pink-500/15 dark:text-pink-300"
          gradientClass="from-pink-500 to-amber-400"
          value={privateCount === undefined ? "—" : <AnimatedNumber value={privateCount} />}
          hint={beyondPage ? "Within loaded repositories" : "Of loaded repositories"}
          pending={repositoriesQuery.isPending}
        />
        <StatCell
          label="Public"
          icon={Globe}
          tileClass="bg-emerald-100 text-emerald-700 dark:bg-emerald-500/15 dark:text-emerald-300"
          gradientClass="from-emerald-400 to-sky-500"
          value={publicCount === undefined ? "—" : <AnimatedNumber value={publicCount} />}
          hint={beyondPage ? "Within loaded repositories" : "Of loaded repositories"}
          pending={repositoriesQuery.isPending}
        />
        <StatCell
          label="APIs to review"
          icon={Radar}
          tileClass="bg-amber-100 text-amber-800 dark:bg-amber-500/15 dark:text-amber-300"
          gradientClass="from-amber-400 to-orange-500"
          value={
            monitoringSummary ? (
              <AnimatedNumber value={monitoringSummary.pending_review} />
            ) : (
              "—"
            )
          }
          hint={
            monitoringSummary?.monitoring
              ? `${monitoringSummary.monitoring} being monitored — see Monitoring`
              : "Agent candidates awaiting your approval"
          }
          pending={monitoringSummaryQuery.isPending}
        />
      </section>

      <section>
        <div className="flex items-end justify-between gap-3">
          <div>
            <h2 className="text-xl font-semibold tracking-tight sm:text-2xl">
              Recently updated
            </h2>
            <p className="mt-1 text-sm text-muted-foreground">
              Sorted by each repository&apos;s last update on GitHub.
            </p>
          </div>
          <Link
            href="/dashboard/repositories"
            className="hidden shrink-0 items-center gap-1 rounded-full bg-muted px-3.5 py-2 text-sm font-medium transition-colors hover:bg-accent sm:inline-flex"
          >
            View all
            <ArrowRight className="size-3.5" aria-hidden />
          </Link>
        </div>

        {repositoriesQuery.isPending ? (
          <div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3" aria-label="Loading repositories">
            {Array.from({ length: 6 }).map((_, i) => (
              <Skeleton key={i} className="h-44 w-full rounded-3xl" />
            ))}
          </div>
        ) : data && data.items.length > 0 ? (
          <div className={cn("mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-3")}>
            {recentlyUpdated.map((repository, index) => (
              <Reveal key={repository.id} delay={index * 70} className="h-full">
                <RepositoryCard repository={repository} />
              </Reveal>
            ))}
          </div>
        ) : (
          <div className="mt-5 flex flex-col items-center gap-2.5 rounded-[1.75rem] border border-dashed bg-card px-6 py-14 text-center">
            <span className="flex size-12 items-center justify-center rounded-2xl bg-gradient-to-br from-violet-500 via-pink-500 to-amber-400 text-white shadow-lg shadow-pink-500/30">
              <FolderGit2 className="size-5.5" aria-hidden />
            </span>
            <p className="text-base font-semibold tracking-tight">
              {error ? "Repositories couldn’t be loaded" : "No repositories yet"}
            </p>
            <p className="max-w-md text-sm text-muted-foreground text-pretty">
              {error
                ? "Fix the problem above and reload the page."
                : "Connect the GitHub App and grant access to repositories — they’ll show up here after syncing."}
            </p>
            {!error ? (
              <Button className="mt-3" render={<Link href="/dashboard/integrations" />}>
                <Plug aria-hidden />
                Connect GitHub
              </Button>
            ) : null}
          </div>
        )}
      </section>

      <p className="rounded-3xl bg-gradient-to-r from-violet-100/80 via-pink-100/70 to-amber-100/80 px-5 py-4 text-sm text-muted-foreground ring-1 ring-foreground/5 dark:from-violet-500/10 dark:via-pink-500/10 dark:to-amber-500/10">
        <span className="font-medium text-foreground">Live now:</span>{" "}
        repository imports, static API scanning, and the monitoring agent
        are available on each repository page — import a repository, run a
        scan, approve the third-party APIs the agent recommends, and
        Inifore will watch their contracts and open a pull request when a
        breaking change is detected.
      </p>
    </div>
  );
}
