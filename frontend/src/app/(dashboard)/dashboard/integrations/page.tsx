import { Suspense } from "react";

import type { Metadata } from "next";
import { headers } from "next/headers";

import { Plug } from "lucide-react";

import { GithubConnect } from "@/components/integrations/github-connect";
import { PageHeader } from "@/components/shared/page-header";
import { Skeleton } from "@/components/ui/skeleton";

export const metadata: Metadata = { title: "GitHub integrations" };

function firstParam(value: string | string[] | undefined): string | undefined {
  return Array.isArray(value) ? value[0] : value;
}

async function IntegrationsContent(props: PageProps<"/dashboard/integrations">) {
  const searchParams = await props.searchParams;
  const github = firstParam(searchParams.github);
  const reason = firstParam(searchParams.reason);

  const requestHeaders = await headers();
  const host = requestHeaders.get("x-forwarded-host") ?? requestHeaders.get("host");
  const protocol =
    requestHeaders.get("x-forwarded-proto") ??
    (host?.startsWith("localhost") || host?.startsWith("127.") ? "http" : "https");
  const callbackUrl = host
    ? `${protocol}://${host}/api/github/callback`
    : "http://localhost:3000/api/github/callback";

  return (
    <GithubConnect
      callbackError={github === "error" ? reason : undefined}
      callbackUrl={callbackUrl}
    />
  );
}

export default function IntegrationsPage(props: PageProps<"/dashboard/integrations">) {
  return (
    <div className="space-y-6">
      <PageHeader
        title="GitHub integrations"
        eyebrow="Connections"
        icon={<Plug className="size-3.5" aria-hidden />}
        eyebrowClassName="bg-violet-100 text-violet-700 dark:bg-violet-500/15 dark:text-violet-300"
        description="Connect the GitHub App so your repositories can be synchronized."
      />
      <Suspense
        fallback={
          <div className="space-y-4" aria-label="Loading integrations">
            <Skeleton className="h-44 w-full" />
            <Skeleton className="h-64 w-full" />
          </div>
        }
      >
        <IntegrationsContent {...props} />
      </Suspense>
    </div>
  );
}
