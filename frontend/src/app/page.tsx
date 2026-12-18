import { Suspense } from "react";

import Link from "next/link";

import {
  ArrowRight,
  Asterisk,
  CircleCheck,
  GitBranch,
  Plug,
  Radar,
  RefreshCw,
  ShieldCheck,
  Sparkles,
} from "lucide-react";

import { Hero, TiltShowcase } from "@/components/landing/hero-motion";
import { BrandMark } from "@/components/layout/brand-mark";
import { FooterYear } from "@/components/layout/footer-year";
import { SiteNavbar } from "@/components/layout/site-navbar";
import { Reveal } from "@/components/shared/reveal";
import { RepositoryCard } from "@/components/repositories/repository-card";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { getCurrentUserServer } from "@/lib/auth";
import type { GitHubRepositoryResponse } from "@/types/api";

/* ------------------------------------------------------------------ */
/* Session-aware calls-to-action (header + hero variants)              */
/* ------------------------------------------------------------------ */

async function HeaderCtas() {
  const user = await getCurrentUserServer();
  if (user) {
    return (
      <Button
        className="bg-gradient-to-r from-violet-600 via-fuchsia-500 to-pink-500 text-white shadow-md shadow-pink-500/25 hover:opacity-90"
        render={<Link href="/dashboard" />}
      >
        Open dashboard
      </Button>
    );
  }
  return (
    <>
      <Button variant="ghost" className="hidden sm:inline-flex" render={<Link href="/login" />}>
        Sign in
      </Button>
      <Button
        className="bg-gradient-to-r from-violet-600 via-fuchsia-500 to-pink-500 text-white shadow-md shadow-pink-500/25 hover:opacity-90"
        render={<Link href="/register" />}
      >
        Get started
      </Button>
    </>
  );
}

async function HeroCtas() {
  const user = await getCurrentUserServer();
  if (user) {
    return (
      <Button
        size="lg"
        className="bg-gradient-to-r from-violet-600 via-fuchsia-500 to-pink-500 text-white shadow-lg shadow-pink-500/30 transition-transform hover:scale-[1.03] hover:opacity-95"
        render={<Link href="/dashboard" />}
      >
        Open your dashboard
        <ArrowRight aria-hidden />
      </Button>
    );
  }
  return (
    <>
      <Button
        size="lg"
        className="bg-gradient-to-r from-violet-600 via-fuchsia-500 to-pink-500 text-white shadow-lg shadow-pink-500/30 transition-transform hover:scale-[1.03] hover:opacity-95"
        render={<Link href="/register" />}
      >
        Create free account
        <ArrowRight aria-hidden />
      </Button>
      <Button
        size="lg"
        variant="outline"
        className="bg-card shadow-sm transition-transform hover:scale-[1.03]"
        render={<Link href="/login" />}
      >
        Sign in
      </Button>
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Product mockup (illustrative sample data, styled like the app)      */
/* ------------------------------------------------------------------ */

const SAMPLE_REPOS: GitHubRepositoryResponse[] = [
  {
    id: "sample-1",
    github_installation_id: "sample-installation",
    github_repo_id: 101,
    name: "checkout-api",
    full_name: "acme/checkout-api",
    description: "Payments service · Stripe integration",
    is_private: true,
    default_branch: "main",
    html_url: "https://github.com/acme/checkout-api",
    owner_login: "acme",
    github_updated_at: "2026-12-15T10:24:00Z",
    is_accessible: true,
  },
  {
    id: "sample-2",
    github_installation_id: "sample-installation",
    github_repo_id: 102,
    name: "billing-worker",
    full_name: "acme/billing-worker",
    description: "Async invoicing jobs and webhooks",
    is_private: true,
    default_branch: "main",
    html_url: "https://github.com/acme/billing-worker",
    owner_login: "acme",
    github_updated_at: "2026-12-14T16:02:00Z",
    is_accessible: true,
  },
  {
    id: "sample-3",
    github_installation_id: "sample-installation",
    github_repo_id: 103,
    name: "mobile-app",
    full_name: "acme/mobile-app",
    description: "Customer-facing React Native app",
    is_private: false,
    default_branch: "develop",
    html_url: "https://github.com/acme/mobile-app",
    owner_login: "acme",
    github_updated_at: "2026-12-12T09:41:00Z",
    is_accessible: true,
  },
];

function ProductMockup() {
  return (
    <div className="overflow-hidden rounded-[2rem] bg-card text-left shadow-[0_2px_4px_rgb(60_30_100/0.06),0_40px_90px_-24px_rgb(80_40_140/0.35)] ring-1 ring-foreground/10">
      <div className="flex items-center gap-2 border-b border-border/70 px-5 py-3">
        <span className="size-2.5 rounded-full bg-rose-400" aria-hidden />
        <span className="size-2.5 rounded-full bg-amber-400" aria-hidden />
        <span className="size-2.5 rounded-full bg-emerald-400" aria-hidden />
        <span className="mx-auto rounded-full bg-muted px-3.5 py-1 font-mono text-xs text-muted-foreground">
          inifore.app/dashboard
        </span>
        <span className="w-10" aria-hidden />
      </div>
      <div className="space-y-5 p-5 sm:p-7">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <p className="text-lg font-semibold tracking-tight">Repositories</p>
            <p className="text-sm text-muted-foreground">acme · 3 imported</p>
          </div>
          <span className="inline-flex items-center gap-1.5 rounded-full bg-gradient-to-r from-violet-600 to-pink-500 px-3.5 py-2 text-sm font-medium text-white shadow-md shadow-pink-500/25">
            <Plug className="size-4" aria-hidden />
            Import repository
          </span>
        </div>
        <div className="grid gap-4 sm:grid-cols-3">
          {SAMPLE_REPOS.map((repo) => (
            <RepositoryCard key={repo.id} repository={repo} />
          ))}
        </div>
        <div className="flex flex-wrap items-center gap-x-5 gap-y-2 rounded-2xl bg-gradient-to-r from-emerald-50 to-sky-50 px-4 py-3.5 text-sm dark:from-emerald-500/10 dark:to-sky-500/10">
          <span className="inline-flex items-center gap-1.5 font-medium text-foreground">
            <CircleCheck className="size-4 text-emerald-600 dark:text-emerald-400" aria-hidden />
            Import completed
          </span>
          <span className="inline-flex items-center gap-1.5 font-mono text-xs text-muted-foreground">
            <GitBranch className="size-3.5" aria-hidden />
            main
          </span>
          <span className="font-mono text-xs text-muted-foreground" title="47d53e1fba4161a635d5c027be006f060bec37be">
            47d53e1fba41
          </span>
          <span className="text-muted-foreground">248 files · 1.2 MB</span>
          <div
            className="relative h-1.5 w-full basis-full overflow-hidden rounded-full bg-foreground/10"
            aria-hidden
          >
            <div className="landing-progress h-full rounded-full bg-gradient-to-r from-emerald-400 to-sky-500" />
          </div>
        </div>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Landing page                                                        */
/* ------------------------------------------------------------------ */

const FEATURES = [
  {
    icon: Plug,
    tileClass: "bg-violet-600 text-white shadow-md shadow-violet-500/30",
    cardClass:
      "bg-gradient-to-br from-violet-50 via-card to-card dark:from-violet-500/10",
    title: "Connect in minutes",
    description:
      "Install the GitHub App, pick the account and repositories you want, and you’re redirected straight back into the app. Access is scoped to exactly what you grant.",
  },
  {
    icon: RefreshCw,
    tileClass: "bg-sky-500 text-white shadow-md shadow-sky-500/30",
    cardClass: "bg-gradient-to-br from-sky-50 via-card to-card dark:from-sky-500/10",
    title: "Always in sync",
    description:
      "Repository metadata refreshes from GitHub whenever you open the list. Renames, visibility changes, and revoked access are reflected automatically — nothing goes stale.",
  },
  {
    icon: ShieldCheck,
    tileClass: "bg-emerald-500 text-white shadow-md shadow-emerald-500/30",
    cardClass:
      "bg-gradient-to-br from-emerald-50 via-card to-card dark:from-emerald-500/10",
    title: "Imports you can trust",
    description:
      "Every clone is pinned to an exact commit SHA, verified after checkout, and fetched with a short-lived installation token that never touches disk, URLs, or logs.",
  },
  {
    icon: Radar,
    tileClass: "bg-amber-500 text-white shadow-md shadow-amber-500/30",
    cardClass: "bg-gradient-to-br from-amber-50 via-card to-card dark:from-amber-500/10",
    title: "Built for what’s next",
    description:
      "Imported source lands in a managed workspace ready for API discovery. Change detection and AI-assisted migrations are in development — the pipeline starts here.",
  },
] as const;

const MARQUEE_ITEMS = [
  "GitHub App installs",
  "Pinned-commit imports",
  "Background cloning",
  "Sync-on-read repositories",
  "Celery workers",
  "PostgreSQL",
  "FastAPI",
  "Next.js",
] as const;

const STEPS = [
  {
    numClass: "bg-violet-600 shadow-md shadow-violet-500/40",
    cardClass: "bg-gradient-to-b from-violet-50 to-card dark:from-violet-500/10",
    title: "Create your account",
    description: "Register with an email and password — it takes seconds, no credit card.",
  },
  {
    numClass: "bg-sky-500 shadow-md shadow-sky-500/40",
    cardClass: "bg-gradient-to-b from-sky-50 to-card dark:from-sky-500/10",
    title: "Install the GitHub App",
    description:
      "Choose the repositories to grant. GitHub sends you back here and the backend records the installation.",
  },
  {
    numClass: "bg-amber-500 shadow-md shadow-amber-500/40",
    cardClass: "bg-gradient-to-b from-amber-50 to-card dark:from-amber-500/10",
    title: "Import at a pinned commit",
    description:
      "Pick a repository, hit Import, and watch the background clone complete at the exact branch-head SHA.",
  },
] as const;

export default function Home() {
  return (
    <div className="min-h-dvh bg-background">
      <SiteNavbar>
        <Suspense
          fallback={
            <>
              <Skeleton className="hidden h-9 w-20 rounded-full sm:block" />
              <Skeleton className="h-9 w-28 rounded-full" />
            </>
          }
        >
          <HeaderCtas />
        </Suspense>
      </SiteNavbar>

      <main>
        {/* Hero */}
        <Hero>
          <Suspense
            fallback={
              <>
                <Skeleton className="h-11 w-48 rounded-full" />
                <Skeleton className="h-11 w-32 rounded-full" />
              </>
            }
          >
            <HeroCtas />
          </Suspense>
        </Hero>

        {/* Product mockup */}
        <section className="mx-auto w-full max-w-6xl px-4 pb-20 sm:px-6">
          <div className="relative rounded-[2.5rem] bg-gradient-to-br from-violet-200/60 via-pink-100/60 to-amber-200/60 p-3 ring-1 ring-foreground/5 sm:p-6 dark:from-violet-500/15 dark:via-pink-500/10 dark:to-amber-500/10">
            <TiltShowcase>
              <ProductMockup />
            </TiltShowcase>
            <div
              aria-hidden
              className="landing-float absolute top-14 -left-2 z-10 hidden -rotate-3 items-center gap-2 rounded-2xl bg-card px-4 py-3 shadow-[0_2px_4px_rgb(60_30_100/0.08),0_16px_36px_-12px_rgb(60_30_100/0.3)] ring-1 ring-foreground/10 lg:flex"
            >
              <GitBranch className="size-4 text-violet-600 dark:text-violet-400" />
              <span className="font-mono text-xs font-medium">main · 47d53e1fba41</span>
            </div>
            <div
              aria-hidden
              className="landing-float-delayed absolute -right-2 bottom-14 z-10 hidden rotate-2 items-center gap-2 rounded-2xl bg-card px-4 py-3 shadow-[0_2px_4px_rgb(60_30_100/0.08),0_16px_36px_-12px_rgb(60_30_100/0.3)] ring-1 ring-foreground/10 lg:flex"
            >
              <CircleCheck className="size-4 text-emerald-600 dark:text-emerald-400" />
              <span className="text-xs font-medium">Cloned · verified · ready</span>
            </div>
          </div>
          <p className="mt-6 text-center text-sm text-muted-foreground">
            Works with GitHub App installations on the accounts and
            repositories you choose — nothing more, nothing less.
          </p>
        </section>

        {/* Marquee */}
        <div
          aria-hidden
          className="overflow-hidden pb-14"
          style={{
            WebkitMaskImage:
              "linear-gradient(to right, transparent, black 12%, black 88%, transparent)",
            maskImage:
              "linear-gradient(to right, transparent, black 12%, black 88%, transparent)",
          }}
        >
          <div className="landing-marquee-track flex w-max items-center gap-8 pr-8">
            {[...MARQUEE_ITEMS, ...MARQUEE_ITEMS].map((item, i) => (
              <span
                key={i}
                className="inline-flex items-center gap-8 text-sm font-medium whitespace-nowrap text-muted-foreground"
              >
                <span>{item}</span>
                <Asterisk className="animate-spin-slow size-4 text-pink-500" />
              </span>
            ))}
          </div>
        </div>

        {/* Features */}
        <section id="product" className="mx-auto w-full max-w-6xl scroll-mt-28 px-4 pb-20 sm:px-6">
          <Reveal>
            <span className="inline-flex items-center gap-1.5 rounded-full bg-pink-100 px-3.5 py-1.5 text-xs font-bold tracking-wide text-pink-700 uppercase dark:bg-pink-500/15 dark:text-pink-300">
              <Sparkles className="size-3.5" aria-hidden />
              The platform
            </span>
            <h2 className="mt-4 max-w-xl text-3xl font-semibold tracking-tight text-balance sm:text-4xl">
              Everything before the clever part, done properly.
            </h2>
            <p className="mt-3 max-w-2xl text-base text-pretty text-muted-foreground sm:text-lg">
              Accounts, GitHub connection, sync, and secure imports — the
              unglamorous plumbing, handled with care.
            </p>
          </Reveal>
          <div className="mt-10 grid gap-4 sm:grid-cols-2">
            {FEATURES.map((feature, featureIndex) => {
              const Icon = feature.icon;
              return (
                <Reveal key={feature.title} delay={featureIndex * 90} className="h-full">
                  <article
                    className={`group h-full rounded-3xl p-7 ring-1 ring-foreground/10 transition-all duration-300 hover:-translate-y-1.5 hover:shadow-[0_24px_50px_-18px_rgb(80_40_140/0.3)] sm:p-8 ${feature.cardClass}`}
                  >
                    <span
                      className={`flex size-12 items-center justify-center rounded-2xl transition-transform duration-300 group-hover:scale-110 group-hover:-rotate-6 ${feature.tileClass}`}
                    >
                      <Icon className="size-5.5" aria-hidden />
                    </span>
                    <h3 className="mt-5 text-lg font-semibold tracking-tight">
                      {feature.title}
                    </h3>
                    <p className="mt-2 leading-relaxed text-pretty text-muted-foreground">
                      {feature.description}
                    </p>
                  </article>
                </Reveal>
              );
            })}
          </div>
        </section>

        {/* How it works */}
        <section id="how" className="scroll-mt-28 border-y border-border/70 bg-gradient-to-b from-violet-100/50 via-pink-50/40 to-amber-100/40 dark:from-violet-500/5 dark:via-transparent dark:to-amber-500/5">
          <div className="mx-auto w-full max-w-6xl px-4 py-20 sm:px-6">
            <Reveal>
              <h2 className="text-3xl font-semibold tracking-tight text-balance sm:text-4xl">
                From sign-up to imported code in three steps
              </h2>
            </Reveal>
            <ol className="relative mt-10 grid gap-4 md:grid-cols-3">
              {STEPS.map((step, index) => (
                <Reveal key={step.title} delay={index * 120} className="h-full">
                  <li
                    className={`h-full rounded-3xl p-7 ring-1 ring-foreground/10 transition-all duration-300 hover:-translate-y-1.5 hover:shadow-[0_24px_50px_-18px_rgb(80_40_140/0.3)] sm:p-8 ${step.cardClass}`}
                  >
                    <span
                      className={`flex size-10 items-center justify-center rounded-full text-sm font-bold text-white ${step.numClass}`}
                    >
                      {index + 1}
                    </span>
                    <h3 className="mt-5 text-lg font-semibold tracking-tight">{step.title}</h3>
                    <p className="mt-2 leading-relaxed text-pretty text-muted-foreground">
                      {step.description}
                    </p>
                  </li>
                </Reveal>
              ))}
            </ol>
          </div>
        </section>

        {/* Import band */}
        <section id="import" className="mx-auto w-full max-w-6xl scroll-mt-28 px-4 py-20 sm:px-6">
          <div className="grid items-center gap-10 lg:grid-cols-2">
            <Reveal>
              <div>
                <h2 className="text-3xl font-semibold tracking-tight text-balance sm:text-4xl">
                  Every clone pinned to an exact commit.
                </h2>
                <p className="mt-4 max-w-lg text-base leading-relaxed text-pretty text-muted-foreground sm:text-lg">
                  Imports run in the background with a fresh, short-lived
                  installation token. The checked-out commit is verified
                  against the SHA resolved from GitHub, hooks and submodules
                  stay inert, and the source lands in an isolated workspace —
                  ready for analysis, never executed.
                </p>
                <div className="mt-7">
                  <Button
                    size="lg"
                    className="bg-gradient-to-r from-violet-600 via-fuchsia-500 to-pink-500 text-white shadow-lg shadow-pink-500/25 transition-transform hover:scale-[1.03] hover:opacity-95"
                    render={<Link href="/register" />}
                  >
                    Try importing a repository
                    <ArrowRight aria-hidden />
                  </Button>
                </div>
              </div>
            </Reveal>
            <Reveal delay={120}>
              <div className="overflow-hidden rounded-3xl bg-card shadow-[0_24px_50px_-18px_rgb(80_40_140/0.25)] ring-1 ring-foreground/10">
                <div aria-hidden className="gradient-pan h-1.5 bg-gradient-to-r from-violet-500 via-pink-500 to-amber-400" />
                <div className="p-6 sm:p-7">
                  <div className="flex items-center justify-between gap-3">
                    <p className="font-semibold tracking-tight">acme/checkout-api</p>
                    <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500 px-3 py-1 text-xs font-bold text-white shadow-md shadow-emerald-500/30">
                      <CircleCheck className="size-3.5" aria-hidden />
                      Completed
                    </span>
                  </div>
                  <dl className="mt-5 space-y-3 text-sm">
                    <div className="flex items-center justify-between gap-3">
                      <dt className="text-muted-foreground">Branch</dt>
                      <dd className="inline-flex items-center gap-1.5 rounded-full bg-violet-100 px-2.5 py-1 font-mono text-xs font-bold text-violet-700 dark:bg-violet-500/15 dark:text-violet-300">
                        <GitBranch className="size-3.5" aria-hidden />
                        main
                      </dd>
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <dt className="text-muted-foreground">Commit</dt>
                      <dd className="font-mono text-xs font-medium">47d53e1fba41…</dd>
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <dt className="text-muted-foreground">Files / size</dt>
                      <dd className="font-medium">248 files · 1.2 MB</dd>
                    </div>
                    <div className="flex items-center justify-between gap-3">
                      <dt className="text-muted-foreground">Verified</dt>
                      <dd className="inline-flex items-center gap-1.5 font-medium">
                        <ShieldCheck className="size-4 text-emerald-600 dark:text-emerald-400" aria-hidden />
                        HEAD equals pinned SHA
                      </dd>
                    </div>
                  </dl>
                </div>
              </div>
            </Reveal>
          </div>
        </section>

        {/* Final CTA */}
        <section className="mx-auto w-full max-w-6xl px-4 pb-24 sm:px-6">
          <Reveal>
            <div className="gradient-pan relative overflow-hidden rounded-[2.5rem] bg-gradient-to-br from-violet-600 via-fuchsia-600 to-amber-500 px-6 py-16 text-center text-white shadow-[0_32px_70px_-20px_rgb(150_40_180/0.55)] sm:py-20">
              <div aria-hidden className="landing-float absolute -top-16 -left-10 size-56 rounded-full bg-white/15 blur-3xl" />
              <div aria-hidden className="landing-float-delayed absolute -right-10 -bottom-20 size-64 rounded-full bg-white/10 blur-3xl" />
              <Asterisk aria-hidden className="animate-wiggle absolute top-8 right-10 size-8 text-white/40 max-sm:hidden" />
              <Sparkles aria-hidden className="animate-wiggle absolute bottom-10 left-10 size-7 text-white/40 max-sm:hidden" />
              <div className="relative">
                <h2 className="mx-auto max-w-2xl text-3xl font-semibold tracking-tight text-balance text-white sm:text-4xl">
                  Start with your repositories. Stay ahead of API changes.
                </h2>
                <p className="mx-auto mt-4 max-w-xl text-base text-pretty text-white/85 sm:text-lg">
                  Create an account, connect GitHub, and import your first
                  repository at a pinned commit.
                </p>
                <div className="mt-8 flex flex-wrap items-center justify-center gap-3">
                  <Button
                    size="lg"
                    className="bg-white text-fuchsia-950 shadow-lg transition-transform hover:scale-[1.03] hover:bg-white/90"
                    render={<Link href="/register" />}
                  >
                    Create free account
                    <ArrowRight aria-hidden />
                  </Button>
                  <Button
                    size="lg"
                    variant="outline"
                    className="border-white/50 bg-transparent text-white hover:bg-white/10 hover:text-white"
                    render={<Link href="/login" />}
                  >
                    Sign in
                  </Button>
                </div>
              </div>
            </div>
          </Reveal>
        </section>
      </main>

      <footer className="border-t border-border/70">
        <div className="mx-auto flex w-full max-w-6xl flex-col gap-6 px-4 py-10 sm:flex-row sm:items-start sm:justify-between sm:px-6">
          <div>
            <BrandMark href="/" label="Inifore home" />
            <p className="mt-3 max-w-xs text-sm text-muted-foreground">
              API change detection &amp; AI-powered migrations Platform.
            </p>
          </div>
          <nav aria-label="Footer" className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
            <Link href="/dashboard" className="font-medium text-muted-foreground transition-colors hover:text-violet-600 dark:hover:text-violet-400">
              Dashboard
            </Link>
            <Link href="/dashboard/repositories" className="font-medium text-muted-foreground transition-colors hover:text-sky-600 dark:hover:text-sky-400">
              Repositories
            </Link>
            <Link href="/dashboard/integrations" className="font-medium text-muted-foreground transition-colors hover:text-pink-600 dark:hover:text-pink-400">
              Integrations
            </Link>
            <Link href="/dashboard/settings" className="font-medium text-muted-foreground transition-colors hover:text-amber-600 dark:hover:text-amber-400">
              Settings
            </Link>
          </nav>
        </div>
        <div className="border-t border-border/70 py-5 text-center text-xs text-muted-foreground">
          ©{" "}
          <Suspense fallback="2026">
            <FooterYear />
          </Suspense>{" "}
          Inifore
        </div>
      </footer>
    </div>
  );
}
