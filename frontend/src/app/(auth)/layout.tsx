import type { ReactNode } from "react";

import { Asterisk, Circle } from "lucide-react";

import { BrandMark } from "@/components/layout/brand-mark";
import { ThemeToggle } from "@/components/layout/theme-toggle";
import { AuthProvider } from "@/providers/auth-provider";

export default function AuthLayout({ children }: { children: ReactNode }) {
  return (
    <AuthProvider enableUserFetch={false}>
      <div className="relative flex min-h-dvh flex-col overflow-hidden bg-background">
        {/* Vibrant Mobbin wash: aurora blobs + dot grid. */}
        <div aria-hidden className="pointer-events-none absolute inset-0">
          <div className="bg-dots absolute inset-0 opacity-50 [mask-image:radial-gradient(ellipse_65%_55%_at_50%_40%,black,transparent)]" />
          <div className="aurora-drift absolute -top-24 -left-24 size-80 rounded-full bg-violet-300/40 blur-3xl dark:bg-violet-600/20" />
          <div className="aurora-drift-delayed absolute top-16 -right-24 size-96 rounded-full bg-pink-300/40 blur-3xl dark:bg-pink-600/15" />
          <div className="absolute -bottom-32 left-1/3 size-72 rounded-full bg-amber-300/40 blur-3xl dark:bg-amber-500/10" />
          <span className="animate-bob absolute top-[18%] left-[12%] hidden lg:block" style={{ "--bob-rotate": "-10deg" } as React.CSSProperties}>
            <Asterisk className="size-9 text-violet-500/60" aria-hidden />
          </span>
          <span className="animate-bob absolute right-[10%] bottom-[22%] hidden [animation-delay:1.2s] lg:block" style={{ "--bob-rotate": "14deg" } as React.CSSProperties}>
            <Circle className="size-6 fill-pink-400/60 text-pink-500/60" aria-hidden />
          </span>
        </div>

        <header className="relative flex h-16 items-center justify-between px-4 sm:px-6">
          <BrandMark href="/" label="Home" />
          <ThemeToggle />
        </header>
        <main className="relative flex flex-1 items-center justify-center px-4 py-12">
          <div className="w-full max-w-md">{children}</div>
        </main>
      </div>
    </AuthProvider>
  );
}
