import { Globe, Lock } from "lucide-react";

import { Badge } from "@/components/ui/badge";

/** Public/private visibility badge for a repository. */
export function RepositoryVisibilityBadge({ isPrivate }: { isPrivate: boolean }) {
  if (isPrivate) {
    return (
      <Badge className="border-violet-200 bg-violet-100 text-violet-700 dark:border-violet-500/30 dark:bg-violet-500/15 dark:text-violet-300">
        <Lock aria-hidden />
        Private
      </Badge>
    );
  }
  return (
    <Badge className="border-emerald-200 bg-emerald-50 text-emerald-700 dark:border-emerald-500/30 dark:bg-emerald-500/10 dark:text-emerald-300">
      <Globe aria-hidden />
      Public
    </Badge>
  );
}
