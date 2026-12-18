"use client";

import Link from "next/link";

import { motion } from "motion/react";

import { cn } from "@/lib/utils";

/** Gradient "i" tile + wordmark, shared by landing, auth and dashboard navbars. */
export function BrandMark({
  href = "/",
  label = "Inifore home",
  className,
  compact = false,
}: {
  href?: string;
  label?: string;
  className?: string;
  compact?: boolean;
}) {
  return (
    <Link
      href={href}
      aria-label={label}
      className={cn("group flex shrink-0 items-center gap-2.5", className)}
    >
      <motion.span
        whileHover={{ rotate: -8, scale: 1.08 }}
        whileTap={{ scale: 0.92 }}
        transition={{ type: "spring", stiffness: 400, damping: 18 }}
        className="flex size-9 items-center justify-center rounded-xl bg-gradient-to-br from-violet-600 via-pink-500 to-amber-400 text-lg font-bold text-white shadow-md shadow-pink-500/30"
        aria-hidden
      >
        i
      </motion.span>
      {compact ? null : (
        <span className="text-[15px] font-semibold tracking-tight">
          Inifore
          <span className="ml-1.5 hidden rounded-full bg-violet-100 px-2 py-0.5 align-middle text-[10px] font-bold tracking-wide text-violet-700 uppercase sm:inline-block dark:bg-violet-500/20 dark:text-violet-300">
            Beta
          </span>
        </span>
      )}
    </Link>
  );
}
