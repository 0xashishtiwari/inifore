"use client";

import { useState } from "react";

import { useMutation } from "@tanstack/react-query";
import { LoaderCircle } from "lucide-react";
import Link from "next/link";

import { ErrorAlert } from "@/components/shared/error-alert";
import { Reveal } from "@/components/shared/reveal";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { GithubIcon } from "@/components/ui/github-icon";
import { ApiError } from "@/lib/api-client";
import { initiateGitHubInstallation } from "@/services/github-service";

const STEPS = [
  {
    title: "Start the installation",
    description:
      "The button below asks the backend to issue a single-use, expiring state value bound to your account.",
  },
  {
    title: "Install the GitHub App",
    description:
      "You are sent to GitHub to choose the account and repositories to grant. Only repositories you select are ever synchronized.",
  },
  {
    title: "GitHub redirects back to this app",
    description:
      "GitHub returns to this app's callback route, which forwards the result to the backend. The backend verifies the installation with GitHub and records it against your account, then you are redirected to your repositories. No tokens are stored or shown here.",
  },
  {
    title: "Repositories sync on open",
    description:
      "Open Repositories to pull the granted repositories into the platform. Returning here afterwards lets you verify the sync.",
  },
] as const;

const CALLBACK_ERROR_MESSAGES: Record<string, string> = {
  invalid_state:
    "This connection link was invalid or had expired (connection states last 10 minutes). Click “Connect GitHub” again and complete the GitHub install promptly.",
  missing_params:
    "GitHub redirected back without the expected installation parameters. Make sure the App's Setup URL (below) points to this app's callback route, then try connecting again.",
  already_connected:
    "This GitHub installation is already connected to a different account, so it cannot be linked again.",
  verification_failed:
    "The backend could not verify the installation with GitHub. Check the GitHub App credentials in the backend .env (App ID and private key), then try connecting again.",
  not_configured:
    "The GitHub App is not configured on the server yet (see the backend .env.example).",
  unreachable:
    "The app could not reach the backend during the GitHub callback. Make sure the backend is running (API_BASE_URL), then connect again — connection states expire after 10 minutes.",
  unexpected: "Something went wrong while completing the GitHub connection. Please try again.",
};

interface GithubConnectProps {
  /** Set when redirected here from the GitHub callback with an error. */
  callbackError?: string;
  /** This app's origin, used to show the exact Setup URL to configure. */
  callbackUrl?: string;
}

export function GithubConnect({ callbackError, callbackUrl }: GithubConnectProps) {
  const [serverError, setServerError] = useState<string | null>(null);

  const initiateMutation = useMutation({
    mutationFn: initiateGitHubInstallation,
    onSuccess: (result) => {
      // Full-page redirect to GitHub — the install URL is the real
      // backend-issued URL, not a fabricated OAuth flow.
      window.location.assign(result.install_url);
    },
    onError: (error) => {
      if (error instanceof ApiError && error.status === 503) {
        setServerError(
          "GitHub integration is not configured on the server yet. Please ask the administrator to configure the GitHub App (see the backend .env.example).",
        );
      } else if (error instanceof ApiError) {
        setServerError(error.message);
      } else {
        setServerError("Could not start the GitHub installation. Please try again.");
      }
    },
  });

  const callbackErrorMessage = callbackError
    ? (CALLBACK_ERROR_MESSAGES[callbackError] ?? CALLBACK_ERROR_MESSAGES.unexpected)
    : null;

  return (
    <div className="space-y-4">
      {serverError ? <ErrorAlert title="Could not start installation" message={serverError} /> : null}
      {callbackErrorMessage ? (
        <ErrorAlert title="GitHub connection did not complete" message={callbackErrorMessage} />
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2.5">
            <span className="flex size-9 items-center justify-center rounded-xl bg-foreground text-background shadow-md">
              <GithubIcon className="size-4.5" />
            </span>
            Connect your GitHub account
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-sm text-muted-foreground">
            This platform uses a GitHub App installation (not an OAuth login).
            Connecting grants the backend read access to the repositories you
            select, so it can keep their metadata synchronized.
          </p>
          <div className="flex flex-wrap gap-2">
            <Button
              type="button"
              size="lg"
              className="bg-foreground shadow-lg transition-transform hover:scale-[1.03]"
              onClick={() => {
                setServerError(null);
                initiateMutation.mutate();
              }}
              disabled={initiateMutation.isPending}
            >
              {initiateMutation.isPending ? (
                <>
                  <LoaderCircle className="animate-spin" aria-hidden />
                  Preparing installation…
                </>
              ) : (
                <>
                  <GithubIcon className="size-4" />
                  Connect GitHub
                </>
              )}
            </Button>
            <Button
              type="button"
              size="lg"
              variant="outline"
              className="bg-background"
              render={<Link href="/dashboard/repositories" />}
            >
              Check synchronized repositories
            </Button>
          </div>
        </CardContent>
      </Card>

      <section aria-label="How the connection works">
        <h2 className="text-xl font-semibold tracking-tight">How the connection works</h2>
        <ol className="mt-4 grid gap-4 sm:grid-cols-2">
          {STEPS.map((step, index) => (
            <Reveal key={step.title} delay={index * 90} className="h-full">
              <li className="group h-full rounded-3xl bg-card p-6 ring-1 ring-border transition-all duration-300 hover:-translate-y-1 hover:shadow-[0_20px_44px_-16px_rgb(120_50_180/0.28)]">
                <span
                  className={`flex size-9 items-center justify-center rounded-full text-sm font-bold text-white transition-transform duration-300 group-hover:scale-110 group-hover:-rotate-6 ${
                    [
                      "bg-violet-600 shadow-md shadow-violet-500/40",
                      "bg-sky-500 shadow-md shadow-sky-500/40",
                      "bg-pink-500 shadow-md shadow-pink-500/40",
                      "bg-amber-500 shadow-md shadow-amber-500/40",
                    ][index] ?? "bg-primary text-primary-foreground"
                  }`}
                >
                  {index + 1}
                </span>
                <p className="mt-4 font-semibold tracking-tight">{step.title}</p>
                <p className="mt-1.5 text-sm leading-relaxed text-pretty text-muted-foreground">
                  {step.description}
                </p>
              </li>
            </Reveal>
          ))}
        </ol>
      </section>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">One-time GitHub App setting</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-sm text-muted-foreground">
            For GitHub to send you back here after installing, the App must
            have a <span className="font-medium text-foreground">Setup URL</span>. In
            GitHub: <span className="text-foreground">Settings → Developer settings → GitHub Apps → (your app) → Setup URL</span>,
            set it to:
          </p>
          <code className="block overflow-x-auto rounded-2xl bg-muted px-4 py-3 font-mono text-sm">
            {callbackUrl ?? "http://localhost:3000/api/github/callback"}
          </code>
          <p className="text-sm text-muted-foreground">
            Leave “Request user authorization during installation” <span className="font-medium text-foreground">off</span>.
            Without a Setup URL, GitHub has nowhere to redirect after install,
            the backend never hears about the installation, and no
            repositories can sync. After saving it, click “Connect GitHub”
            above again (states expire after 10 minutes).
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">Connected installations</CardTitle>
        </CardHeader>
        <CardContent>
          <p className="text-sm text-muted-foreground">
            <span className="font-medium text-foreground">Not available yet.</span>{" "}
            The backend records GitHub installations and uses them to sync
            repositories, but it does not expose an endpoint to list them
            (or to disconnect one), so this page cannot show installation
            details. After installing, verify the connection from the{" "}
            <Link href="/dashboard/repositories" className="font-medium text-foreground underline-offset-4 hover:underline">
              Repositories
            </Link>{" "}
            page: repositories granted to the app will appear there.
          </p>
        </CardContent>
      </Card>
    </div>
  );
}
