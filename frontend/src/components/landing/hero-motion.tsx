"use client";

import { useEffect, useState, type ReactNode } from "react";

import {
  AnimatePresence,
  motion,
  useMotionValue,
  useReducedMotion,
  useSpring,
  useTransform,
} from "motion/react";
import { BadgeCheck, GitBranch, ShieldCheck, Sparkles } from "lucide-react";

import { cn } from "@/lib/utils";

/* ------------------------------------------------------------------ */
/* Rotating headline word                                              */
/* ------------------------------------------------------------------ */

const ROTATING_WORDS = [
  { word: "change.", className: "from-violet-600 via-fuchsia-500 to-pink-500" },
  { word: "break.", className: "from-rose-600 via-pink-500 to-amber-500" },
  { word: "shift.", className: "from-sky-600 via-violet-500 to-fuchsia-500" },
  { word: "evolve.", className: "from-emerald-600 via-sky-500 to-violet-500" },
] as const;

function RotatingWord() {
  const reduceMotion = useReducedMotion();
  const [index, setIndex] = useState(0);

  useEffect(() => {
    if (reduceMotion) return;
    const timer = window.setInterval(
      () => setIndex((current) => (current + 1) % ROTATING_WORDS.length),
      2600,
    );
    return () => window.clearInterval(timer);
  }, [reduceMotion]);

  const current = ROTATING_WORDS[index] ?? ROTATING_WORDS[0];

  return (
    <span className="relative inline-block min-w-[4.2ch] align-baseline">
      <AnimatePresence mode="popLayout" initial={false}>
        <motion.span
          key={current.word}
          initial={{ y: reduceMotion ? 0 : 24, opacity: 0, filter: "blur(6px)" }}
          animate={{ y: 0, opacity: 1, filter: "blur(0px)" }}
          exit={{ y: reduceMotion ? 0 : -24, opacity: 0, filter: "blur(6px)" }}
          transition={{ type: "spring", stiffness: 260, damping: 26 }}
          className={cn(
            "landing-gradient-text inline-block bg-gradient-to-r bg-clip-text text-transparent",
            current.className,
          )}
        >
          {current.word}
        </motion.span>
      </AnimatePresence>
    </span>
  );
}

/* ------------------------------------------------------------------ */
/* Floating sticker chip                                               */
/* ------------------------------------------------------------------ */

function Sticker({
  className,
  delay = 0,
  rotate = 0,
  children,
}: {
  className?: string;
  delay?: number;
  rotate?: number;
  children: ReactNode;
}) {
  const reduceMotion = useReducedMotion();
  return (
    <motion.div
      aria-hidden
      initial={{ opacity: 0, scale: 0.7, rotate: rotate - 6 }}
      animate={
        reduceMotion
          ? { opacity: 1, scale: 1, rotate }
          : { opacity: 1, scale: 1, rotate, y: [0, -10, 0] }
      }
      transition={{
        opacity: { delay, duration: 0.4 },
        scale: { delay, type: "spring", stiffness: 260, damping: 18 },
        rotate: { delay, duration: 0.4 },
        y: { duration: 4.5, repeat: Infinity, ease: "easeInOut", delay },
      }}
      className={cn(
        "absolute z-20 hidden items-center gap-2 rounded-2xl bg-card px-4 py-3 shadow-[0_2px_6px_rgb(60_30_100/0.08),0_18px_40px_-12px_rgb(60_30_100/0.3)] ring-1 ring-foreground/10 lg:flex",
        className,
      )}
    >
      {children}
    </motion.div>
  );
}

/* ------------------------------------------------------------------ */
/* Hero                                                                */
/* ------------------------------------------------------------------ */

const container = {
  hidden: {},
  show: { transition: { staggerChildren: 0.09, delayChildren: 0.1 } },
};

const item = {
  hidden: { opacity: 0, y: 26 },
  show: {
    opacity: 1,
    y: 0,
    transition: { type: "spring" as const, stiffness: 160, damping: 22 },
  },
};

export function Hero({ children }: { children: ReactNode }) {
  const reduceMotion = useReducedMotion();

  return (
    <section className="relative overflow-hidden">
      {/* Aurora blobs + dot grid */}
      <div aria-hidden className="pointer-events-none absolute inset-0">
        <div className="bg-dots absolute inset-0 opacity-60 [mask-image:radial-gradient(ellipse_70%_60%_at_50%_35%,black,transparent)]" />
        <motion.div
          animate={reduceMotion ? undefined : { x: [0, 40, -20, 0], y: [0, -24, 12, 0] }}
          transition={{ duration: 16, repeat: Infinity, ease: "easeInOut" }}
          className="absolute -top-28 -left-24 size-80 rounded-full bg-violet-400/40 blur-3xl dark:bg-violet-600/25"
        />
        <motion.div
          animate={reduceMotion ? undefined : { x: [0, -36, 18, 0], y: [0, 20, -14, 0] }}
          transition={{ duration: 19, repeat: Infinity, ease: "easeInOut" }}
          className="absolute top-6 -right-24 size-96 rounded-full bg-pink-300/45 blur-3xl dark:bg-pink-600/20"
        />
        <motion.div
          animate={reduceMotion ? undefined : { x: [0, 24, -30, 0], y: [0, 14, -10, 0] }}
          transition={{ duration: 15, repeat: Infinity, ease: "easeInOut" }}
          className="absolute -bottom-36 left-1/3 size-72 rounded-full bg-amber-300/45 blur-3xl dark:bg-amber-500/15"
        />
        <div className="aurora-drift-delayed absolute top-1/3 right-1/4 size-56 rounded-full bg-sky-300/35 blur-3xl dark:bg-sky-600/15" />
      </div>

      <motion.div
        variants={reduceMotion ? undefined : container}
        initial="hidden"
        animate="show"
        className="relative mx-auto w-full max-w-6xl px-4 pt-14 pb-14 text-center sm:px-6 sm:pt-20"
      >
        <motion.p variants={reduceMotion ? undefined : item}>
          <span className="inline-flex items-center gap-2 rounded-full bg-card px-4 py-1.5 text-sm font-medium shadow-sm ring-1 ring-foreground/10">
            <span className="relative flex size-2">
              <span className="absolute inline-flex size-full animate-ping rounded-full bg-emerald-400 opacity-75" />
              <span className="relative inline-flex size-2 rounded-full bg-emerald-500" />
            </span>
            GitHub App connected · Repository imports are live
            <Sparkles className="size-3.5 text-amber-500" aria-hidden />
          </span>
        </motion.p>

        <motion.h1
          variants={reduceMotion ? undefined : item}
          className="mx-auto mt-7 max-w-3xl text-5xl font-semibold tracking-tight text-balance sm:text-6xl sm:leading-[1.05] lg:text-7xl"
        >
          Know when the APIs you depend on{" "}
          <RotatingWord />
        </motion.h1>

        <motion.p
          variants={reduceMotion ? undefined : item}
          className="mx-auto mt-6 max-w-2xl text-lg leading-relaxed text-pretty text-muted-foreground sm:text-xl"
        >
          Connect GitHub, sync your repositories, and import code at a pinned
          commit — the foundation for detecting breaking API changes before
          they break you.
        </motion.p>

        <motion.div
          variants={reduceMotion ? undefined : item}
          className="mt-9 flex flex-wrap items-center justify-center gap-3"
        >
          {children}
        </motion.div>

        <motion.p
          variants={reduceMotion ? undefined : item}
          className="mt-4 text-sm text-muted-foreground"
        >
          Free while in development · No credit card required
        </motion.p>
      </motion.div>

      <Sticker className="-top-2 left-[6%] xl:left-[12%]" delay={0.7} rotate={-5}>
        <GitBranch className="size-4 text-violet-600 dark:text-violet-400" aria-hidden />
        <span className="font-mono text-xs font-medium">main · 47d53e1fba41</span>
      </Sticker>
      <Sticker className="top-16 right-[5%] xl:right-[11%]" delay={0.9} rotate={4}>
        <ShieldCheck className="size-4 text-emerald-600 dark:text-emerald-400" aria-hidden />
        <span className="text-xs font-medium">SHA verified</span>
      </Sticker>
      <Sticker className="top-[58%] left-[3%] xl:left-[7%]" delay={1.1} rotate={3}>
        <BadgeCheck className="size-4 text-pink-600 dark:text-pink-400" aria-hidden />
        <span className="text-xs font-medium">Cloned · verified · ready</span>
      </Sticker>
    </section>
  );
}

/* ------------------------------------------------------------------ */
/* 3D-tilt showcase wrapper (mouse parallax, touch-safe)               */
/* ------------------------------------------------------------------ */

export function TiltShowcase({ children }: { children: ReactNode }) {
  const reduceMotion = useReducedMotion();
  const mx = useMotionValue(0);
  const my = useMotionValue(0);
  const rotateX = useSpring(useTransform(my, [-0.5, 0.5], [4, -4]), {
    stiffness: 180,
    damping: 22,
  });
  const rotateY = useSpring(useTransform(mx, [-0.5, 0.5], [-5, 5]), {
    stiffness: 180,
    damping: 22,
  });

  if (reduceMotion) return <>{children}</>;

  return (
    <motion.div
      initial={{ opacity: 0, y: 48, scale: 0.97 }}
      whileInView={{ opacity: 1, y: 0, scale: 1 }}
      viewport={{ once: true, margin: "-80px" }}
      transition={{ type: "spring", stiffness: 120, damping: 20 }}
      onMouseMove={(event) => {
        const rect = event.currentTarget.getBoundingClientRect();
        mx.set((event.clientX - rect.left) / rect.width - 0.5);
        my.set((event.clientY - rect.top) / rect.height - 0.5);
      }}
      onMouseLeave={() => {
        mx.set(0);
        my.set(0);
      }}
      style={{ rotateX, rotateY, transformPerspective: 1100 }}
      className="will-change-transform"
    >
      {children}
    </motion.div>
  );
}
