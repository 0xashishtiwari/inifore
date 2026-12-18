"use client";

import { useState, type ReactNode } from "react";

import { AnimatePresence, motion } from "motion/react";
import { Menu, Sparkles, X } from "lucide-react";

import { BrandMark } from "@/components/layout/brand-mark";
import { ThemeToggle } from "@/components/layout/theme-toggle";
import { useScrolled } from "@/hooks/use-scrolled";
import { cn } from "@/lib/utils";

export interface SiteNavLink {
  href: string;
  label: string;
}

const DEFAULT_LINKS: SiteNavLink[] = [
  { href: "#product", label: "Product" },
  { href: "#how", label: "How it works" },
  { href: "#import", label: "Imports" },
];

/**
 * Mobbin-style floating pill navbar: glass, rounded-full, slides in on load,
 * gains depth on scroll. `children` is the (server-rendered) CTA slot.
 */
export function SiteNavbar({
  children,
  links = DEFAULT_LINKS,
}: {
  children?: ReactNode;
  links?: SiteNavLink[];
}) {
  const scrolled = useScrolled();
  const [open, setOpen] = useState(false);

  return (
    <motion.header
      initial={{ y: -72, opacity: 0 }}
      animate={{ y: 0, opacity: 1 }}
      transition={{ type: "spring", stiffness: 180, damping: 22 }}
      className="sticky top-3 z-50 px-3 sm:top-4 sm:px-6"
    >
      <div className="relative mx-auto w-full max-w-6xl">
        <div
          className={cn(
            "flex items-center gap-2 rounded-full py-2 pr-2 pl-4 transition-all duration-300 sm:pl-5",
            scrolled || open
              ? "bg-card/85 shadow-[0_8px_30px_-10px_rgb(80_40_140/0.25)] ring-1 ring-foreground/10 backdrop-blur-xl"
              : "bg-card/50 ring-1 ring-foreground/5 backdrop-blur-md",
          )}
        >
          <BrandMark href="/" label="Inifore home" />

          <nav aria-label="Landing" className="ml-4 hidden items-center gap-1 md:flex">
            {links.map((link) => (
              <motion.a
                key={link.href}
                href={link.href}
                whileHover={{ y: -1 }}
                whileTap={{ scale: 0.96 }}
                className="rounded-full px-3.5 py-2 text-sm font-medium text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
              >
                {link.label}
              </motion.a>
            ))}
          </nav>

          <span className="ml-2 hidden items-center gap-1.5 rounded-full bg-gradient-to-r from-violet-100 to-pink-100 px-3 py-1 text-xs font-semibold text-violet-700 lg:inline-flex dark:from-violet-500/15 dark:to-pink-500/15 dark:text-violet-300">
            <Sparkles className="size-3.5" aria-hidden />
            Now in beta
          </span>

          <div className="ml-auto flex items-center gap-1">
            <ThemeToggle />
            {children}
            <button
              type="button"
              onClick={() => setOpen((value) => !value)}
              aria-expanded={open}
              aria-label={open ? "Close menu" : "Open menu"}
              className="inline-flex size-9 items-center justify-center rounded-full text-muted-foreground transition-colors hover:bg-muted hover:text-foreground md:hidden"
            >
              {open ? <X className="size-5" aria-hidden /> : <Menu className="size-5" aria-hidden />}
            </button>
          </div>
        </div>

        <AnimatePresence>
          {open ? (
            <motion.nav
              aria-label="Landing mobile"
              initial={{ opacity: 0, y: -8, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -8, scale: 0.98 }}
              transition={{ type: "spring", stiffness: 320, damping: 26 }}
              className="absolute inset-x-0 top-full mt-2 origin-top rounded-3xl bg-card/95 p-2 shadow-[0_20px_50px_-16px_rgb(80_40_140/0.35)] ring-1 ring-foreground/10 backdrop-blur-xl md:hidden"
            >
              {links.map((link, index) => (
                <motion.a
                  key={link.href}
                  href={link.href}
                  onClick={() => setOpen(false)}
                  initial={{ opacity: 0, x: -10 }}
                  animate={{ opacity: 1, x: 0 }}
                  transition={{ delay: index * 0.06 }}
                  className="block rounded-2xl px-4 py-3 text-sm font-medium text-foreground transition-colors hover:bg-muted"
                >
                  {link.label}
                </motion.a>
              ))}
            </motion.nav>
          ) : null}
        </AnimatePresence>
      </div>
    </motion.header>
  );
}
