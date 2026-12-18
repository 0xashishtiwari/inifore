import { cookies } from "next/headers";
import { NextResponse } from "next/server";

import { AUTH_COOKIE_NAME } from "@/lib/auth-cookie";

/**
 * Logout is client-side token disposal: the backend issues stateless
 * JWTs and has no logout endpoint, so this route simply deletes the
 * HttpOnly cookie. The token itself remains valid until it expires
 * (30 minutes by default) but is no longer presented by this browser.
 */
export async function POST(): Promise<Response> {
  const cookieStore = await cookies();
  cookieStore.delete(AUTH_COOKIE_NAME);
  return NextResponse.json({ ok: true });
}
