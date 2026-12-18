"use client";

/** Current year, rendered client-side (Cache Components forbids Date during prerender). */
export function FooterYear() {
  return <>{new Date().getFullYear()}</>;
}
