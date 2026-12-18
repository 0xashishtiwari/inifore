"use client";

import type { ReactNode } from "react";

import { usePathname } from "next/navigation";

import { motion } from "motion/react";

import { AppTopbar } from "@/components/layout/app-topbar";
import type { UserResponse } from "@/types/api";

/** App frame: floating top nav + centered content column (no sidebar). */
export function DashboardShell({
  user,
  children,
}: {
  user: UserResponse;
  children: ReactNode;
}) {
  const pathname = usePathname();

  return (
    <div className="relative min-h-dvh overflow-x-clip bg-background">
      {/* Subtle Mobbin pastel wash behind the content column. */}
      <div aria-hidden className="pointer-events-none absolute inset-0">
        <div className="aurora-drift absolute -top-32 right-[8%] size-80 rounded-full bg-pink-200/35 blur-3xl dark:bg-pink-600/10" />
        <div className="aurora-drift-delayed absolute top-[420px] -left-32 size-80 rounded-full bg-violet-200/35 blur-3xl dark:bg-violet-600/10" />
        <div className="absolute top-[900px] right-[16%] size-64 rounded-full bg-amber-200/30 blur-3xl dark:bg-amber-500/10" />
      </div>
      <div className="relative">
        <AppTopbar user={user} />
        <main className="mx-auto w-full max-w-6xl px-4 py-8 sm:px-6 sm:py-10">
          {/* Route transition: remounts (and re-animates) per pathname. */}
          <motion.div
            key={pathname}
            initial={{ opacity: 0, y: 14 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.45, ease: [0.22, 1, 0.36, 1] }}
          >
            {children}
          </motion.div>
        </main>
        <footer className="mx-auto w-full max-w-6xl px-4 pb-10 sm:px-6">
          <p className="flex items-center gap-2 text-xs text-muted-foreground">
            <span aria-hidden className="size-1.5 rounded-full bg-gradient-to-r from-violet-500 to-pink-500" />
            Inifore — API Change Detection &amp; AI-Powered Migrations
          </p>
        </footer>
      </div>
    </div>
  );
}
