"use client";

import type { ReactNode } from "react";

import { motion, useReducedMotion } from "motion/react";

import { cn } from "@/lib/utils";

interface PageHeaderProps {
  title: string;
  description?: string;
  actions?: ReactNode;
  /** Small colored chip above the title (Mobbin-style section label). */
  eyebrow?: string;
  /** Tailwind classes for the eyebrow chip. */
  eyebrowClassName?: string;
  /** Rendered icon node (functions can't cross the server/client boundary). */
  icon?: ReactNode;
}

/** Dashboard page heading: soft entrance, optional pastel eyebrow chip + icon. */
export function PageHeader({
  title,
  description,
  actions,
  eyebrow,
  eyebrowClassName,
  icon,
}: PageHeaderProps) {
  const reduceMotion = useReducedMotion();

  return (
    <motion.div
      initial={reduceMotion ? { opacity: 0 } : { opacity: 0, y: 16 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.5, ease: [0.22, 1, 0.36, 1] }}
      className="flex flex-wrap items-start justify-between gap-3"
    >
      <div className="min-w-0">
        {eyebrow ? (
          <span
            className={cn(
              "mb-3 inline-flex items-center gap-1.5 rounded-full px-3 py-1 text-xs font-bold tracking-wide uppercase",
              eyebrowClassName ??
                "bg-violet-100 text-violet-700 dark:bg-violet-500/15 dark:text-violet-300",
            )}
          >
            {icon}
            {eyebrow}
          </span>
        ) : null}
        <h1 className="text-3xl font-semibold tracking-tight text-balance sm:text-4xl">
          {title}
        </h1>
        <motion.span
          aria-hidden
          initial={{ scaleX: 0 }}
          animate={{ scaleX: 1 }}
          transition={{ delay: 0.2, duration: 0.6, ease: [0.22, 1, 0.36, 1] }}
          className="mt-3 block h-1 w-16 origin-left rounded-full bg-gradient-to-r from-violet-500 via-pink-500 to-amber-400"
        />
        {description ? (
          <p className="mt-3 max-w-2xl text-base text-pretty text-muted-foreground">
            {description}
          </p>
        ) : null}
      </div>
      {actions ? (
        <div className="flex shrink-0 flex-wrap items-center gap-2">{actions}</div>
      ) : null}
    </motion.div>
  );
}
