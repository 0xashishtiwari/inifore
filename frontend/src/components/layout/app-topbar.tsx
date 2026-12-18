"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

import { motion } from "motion/react";
import { FolderGit2, LayoutGrid, Plug, Radar, Settings } from "lucide-react";
import type { LucideIcon } from "lucide-react";

import { BrandMark } from "@/components/layout/brand-mark";
import { ThemeToggle } from "@/components/layout/theme-toggle";
import { UserMenu } from "@/components/layout/user-menu";
import { useScrolled } from "@/hooks/use-scrolled";
import { cn } from "@/lib/utils";
import type { UserResponse } from "@/types/api";

export { BrandMark };

const NAV_ITEMS: Array<{ href: string; label: string; icon: LucideIcon }> = [
  { href: "/dashboard", label: "Overview", icon: LayoutGrid },
  { href: "/dashboard/repositories", label: "Repositories", icon: FolderGit2 },
  { href: "/dashboard/monitoring", label: "Monitoring", icon: Radar },
  { href: "/dashboard/integrations", label: "Integrations", icon: Plug },
  { href: "/dashboard/settings", label: "Settings", icon: Settings },
];

function NavLinks({
  className,
  layoutId,
}: {
  className?: string;
  layoutId: string;
}) {
  const pathname = usePathname();

  const isActive = (href: string) =>
    href === "/dashboard"
      ? pathname === href
      : pathname === href || pathname.startsWith(`${href}/`);

  return (
    <nav aria-label="Primary" className={cn("items-center gap-1", className)}>
      {NAV_ITEMS.map((item) => {
        const active = isActive(item.href);
        const Icon = item.icon;
        return (
          <motion.span
            key={item.href}
            whileHover={{ y: -1 }}
            whileTap={{ scale: 0.96 }}
            className="inline-flex shrink-0"
          >
            <Link
              href={item.href}
              aria-current={active ? "page" : undefined}
              className={cn(
                "relative inline-flex items-center gap-1.5 rounded-full px-3.5 py-2 text-sm font-medium whitespace-nowrap transition-colors",
                active
                  ? "text-white"
                  : "text-muted-foreground hover:text-foreground",
              )}
            >
              {active ? (
                <motion.span
                  layoutId={layoutId}
                  transition={{ type: "spring", stiffness: 420, damping: 34 }}
                  className="absolute inset-0 rounded-full bg-gradient-to-r from-violet-600 via-fuchsia-500 to-pink-500 shadow-md shadow-pink-500/30"
                  aria-hidden
                />
              ) : null}
              <Icon className="relative z-10 size-4" aria-hidden />
              <span className="relative z-10">{item.label}</span>
            </Link>
          </motion.span>
        );
      })}
    </nav>
  );
}

/** Mobbin-style floating pill topbar: gradient brand, springy nav pill, account right. */
export function AppTopbar({ user }: { user: UserResponse }) {
  const scrolled = useScrolled();

  return (
    <motion.header
      initial={{ y: -64, opacity: 0 }}
      animate={{ y: 0, opacity: 1 }}
      transition={{ type: "spring", stiffness: 180, damping: 22 }}
      className="sticky top-3 z-40 px-3 sm:top-4 sm:px-6"
    >
      <div
        className={cn(
          "mx-auto w-full max-w-6xl rounded-[1.75rem] transition-all duration-300 md:rounded-full",
          scrolled
            ? "bg-card/85 shadow-[0_8px_30px_-10px_rgb(80_40_140/0.25)] ring-1 ring-foreground/10 backdrop-blur-xl"
            : "bg-card/60 ring-1 ring-foreground/5 backdrop-blur-md",
        )}
      >
        <div className="flex items-center gap-2 py-2 pr-2 pl-4 sm:pl-5">
          <BrandMark href="/dashboard" label="Dashboard home" />
          <NavLinks layoutId="dash-nav-pill" className="ml-3 hidden md:flex" />
          <div className="ml-auto flex items-center gap-1">
            <ThemeToggle />
            <UserMenu user={user} />
          </div>
        </div>
        {/* Mobile nav row */}
        <div className="border-t border-border/60 px-2 py-2 md:hidden">
          <NavLinks layoutId="dash-nav-pill-mobile" className="flex overflow-x-auto" />
        </div>
      </div>
    </motion.header>
  );
}
