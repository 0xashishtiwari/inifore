import { NextResponse } from "next/server";

import { backendUrl } from "@/lib/server/backend";

/**
 * GitHub App Setup URL target (on the FRONTEND origin).
 *
 * Configure this exact URL in GitHub Developer Settings for the App:
 *   Setup URL: http://localhost:3000/api/github/callback
 *   ("Request user authorization during installation" must be OFF.)
 *
 * GitHub redirects the browser here after install/update with
 * ?installation_id=…&setup_action=…&state=…. The state is single-use
 * and bound to the initiating user in the backend database, so we
 * forward the parameters server-side to the backend callback
 * (GET /api/v1/github/callback), which validates/consumes the state,
 * verifies the installation with GitHub, and records it. Only then do
 * we redirect the browser back into the dashboard — the backend
 * endpoint itself returns JSON meant for machines, not a page a user
 * should land on.
 */

function errorReasonFor(status: number): string {
  switch (status) {
    case 400:
      return "invalid_state";
    case 409:
      return "already_connected";
    case 502:
      return "verification_failed";
    case 503:
      return "not_configured";
    default:
      return "unexpected";
  }
}

export async function GET(request: Request): Promise<Response> {
  const url = new URL(request.url);
  const installationId = url.searchParams.get("installation_id");
  const setupAction = url.searchParams.get("setup_action");
  const state = url.searchParams.get("state");

  if (!installationId || !state) {
    return NextResponse.redirect(
      new URL("/dashboard/integrations?github=error&reason=missing_params", url.origin),
      303,
    );
  }

  const backendParams = new URLSearchParams({ installation_id: installationId, state });
  if (setupAction) backendParams.set("setup_action", setupAction);

  let backendStatus: number;
  try {
    const backendResponse = await fetch(
      `${backendUrl("/api/v1/github/callback")}?${backendParams.toString()}`,
      { method: "GET", cache: "no-store" },
    );
    backendStatus = backendResponse.status;
    // Consume the body so the connection is released; its contents
    // (installation identifiers) are not rendered or logged here.
    await backendResponse.text();
  } catch {
    return NextResponse.redirect(
      new URL("/dashboard/integrations?github=error&reason=unreachable", url.origin),
      303,
    );
  }

  if (backendStatus === 200) {
    return NextResponse.redirect(
      new URL("/dashboard/repositories?github=connected", url.origin),
      303,
    );
  }

  return NextResponse.redirect(
    new URL(
      `/dashboard/integrations?github=error&reason=${errorReasonFor(backendStatus)}`,
      url.origin,
    ),
    303,
  );
}
