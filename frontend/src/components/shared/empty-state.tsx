import type { LucideIcon } from "lucide-react";
import type { ReactNode } from "react";

interface EmptyStateProps {
  icon: LucideIcon;
  title: string;
  description?: string;
  children?: ReactNode;
  /** Tailwind classes for the gradient icon tile. */
  iconClassName?: string;
}

export function EmptyState({
  icon: Icon,
  title,
  description,
  children,
  iconClassName = "from-violet-500 via-pink-500 to-amber-400 shadow-pink-500/30",
}: EmptyStateProps) {
  return (
    <div className="flex flex-col items-center justify-center gap-2.5 rounded-[1.75rem] border border-dashed bg-gradient-to-b from-card to-muted/40 px-6 py-14 text-center">
      <div
        className={`flex size-12 items-center justify-center rounded-2xl bg-gradient-to-br text-white shadow-lg transition-transform duration-300 hover:scale-110 hover:-rotate-6 ${iconClassName}`}
      >
        <Icon className="size-5.5" aria-hidden />
      </div>
      <p className="text-base font-semibold tracking-tight">{title}</p>
      {description ? (
        <p className="max-w-md text-sm text-pretty text-muted-foreground">{description}</p>
      ) : null}
      {children ? <div className="mt-3 flex flex-wrap justify-center gap-2">{children}</div> : null}
    </div>
  );
}
