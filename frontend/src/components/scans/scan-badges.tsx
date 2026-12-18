"use client";

import {
  CircleCheck,
  CircleDashed,
  CircleX,
  LoaderCircle,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { cn } from "@/lib/utils";
import type { RepositoryScanStatus } from "@/types/api";

export function ScanStatusBadge({ status }: { status: RepositoryScanStatus }) {
  switch (status) {
    case "COMPLETED":
      return (
        <Badge>
          <CircleCheck aria-hidden />
          Completed
        </Badge>
      );
    case "FAILED":
      return (
        <Badge variant="destructive">
          <CircleX aria-hidden />
          Failed
        </Badge>
      );
    case "PROCESSING":
      return (
        <Badge variant="outline" className="animate-pulse">
          <LoaderCircle className="animate-spin" aria-hidden />
          Processing
        </Badge>
      );
    default:
      return (
        <Badge variant="secondary">
          <CircleDashed aria-hidden />
          Pending
        </Badge>
      );
  }
}

const METHOD_CLASSES: Record<string, string> = {
  GET: "bg-emerald-500/10 text-emerald-700 ring-emerald-600/20 dark:text-emerald-300",
  POST: "bg-sky-500/10 text-sky-700 ring-sky-600/20 dark:text-sky-300",
  PUT: "bg-amber-500/10 text-amber-700 ring-amber-600/25 dark:text-amber-300",
  PATCH: "bg-violet-500/10 text-violet-700 ring-violet-600/20 dark:text-violet-300",
  DELETE: "bg-destructive/10 text-destructive ring-destructive/25",
  HEAD: "bg-muted text-muted-foreground ring-border",
  OPTIONS: "bg-muted text-muted-foreground ring-border",
};

export function HttpMethodBadge({ method }: { method: string | null }) {
  if (!method) {
    return (
      <span className="inline-flex h-5 items-center rounded-4xl bg-muted px-2 font-mono text-[11px] font-medium text-muted-foreground ring-1 ring-border">
        —
      </span>
    );
  }
  const upper = method.toUpperCase();
  return (
    <span
      className={cn(
        "inline-flex h-5 items-center rounded-4xl px-2 font-mono text-[11px] font-semibold ring-1",
        METHOD_CLASSES[upper] ?? "bg-muted text-muted-foreground ring-border",
      )}
    >
      {upper}
    </span>
  );
}

export function ResolutionBadge({ status }: { status: string }) {
  switch (status) {
    case "confirmed":
      return (
        <Badge className="bg-emerald-600 text-white hover:bg-emerald-600/90 dark:bg-emerald-500 dark:text-emerald-950">
          <CircleCheck aria-hidden />
          Confirmed
        </Badge>
      );
    case "inferred":
      return <Badge variant="secondary">Inferred</Badge>;
    case "sdk_detected":
      return <Badge variant="outline">SDK detected</Badge>;
    case "unresolved":
      return <Badge variant="destructive">Unresolved</Badge>;
    default:
      return <Badge variant="outline">{status}</Badge>;
  }
}

export const CLASSIFICATION_LABELS: Record<string, string> = {
  THIRD_PARTY_API: "Third-party API",
  INTERNAL_API: "Internal API",
  LOCAL_OR_DEVELOPMENT: "Local / development",
  CONFIGURATION_OR_DOCUMENTATION: "Configuration / documentation",
  UNKNOWN_EXTERNAL: "Unknown external",
};

export function classificationLabel(classification: string): string {
  return CLASSIFICATION_LABELS[classification] ?? classification;
}

export function ApiClassificationBadge({ classification }: { classification: string }) {
  switch (classification) {
    case "THIRD_PARTY_API":
      return (
        <Badge className="bg-emerald-600 text-white hover:bg-emerald-600/90 dark:bg-emerald-500 dark:text-emerald-950">
          <CircleCheck aria-hidden />
          Third-party
        </Badge>
      );
    case "INTERNAL_API":
      return <Badge variant="secondary">Internal</Badge>;
    case "LOCAL_OR_DEVELOPMENT":
      return <Badge variant="outline">Local / dev</Badge>;
    case "CONFIGURATION_OR_DOCUMENTATION":
      return <Badge variant="outline">Config / docs</Badge>;
    default:
      return <Badge variant="destructive">Unknown external</Badge>;
  }
}

export const INTEGRATION_TYPE_LABELS: Record<string, string> = {
  direct_http: "Direct HTTP",
  sdk: "SDK",
  configuration: "Configuration",
  dependency: "Dependency",
};

export function integrationTypeLabel(type: string): string {
  return INTEGRATION_TYPE_LABELS[type] ?? type;
}

export const INTEGRATION_CATEGORY_LABELS: Record<string, string> = {
  API_INTEGRATION: "API integration",
  EXTERNAL_SDK: "External SDK (no operation observed)",
  EXTERNAL_ASSET: "External asset",
  EXTERNAL_LINK: "External link",
  CONFIGURATION_OR_DOCUMENTATION: "Configuration / documentation",
  UNKNOWN_EXTERNAL: "Unknown external",
  INTERNAL_API: "Internal API",
  LOCAL_OR_DEVELOPMENT: "Local / development",
  FRAMEWORK: "Framework",
  UTILITY_LIBRARY: "Utility library",
};

export function integrationCategoryLabel(category: string | null): string {
  if (!category) return "Unclassified";
  return INTEGRATION_CATEGORY_LABELS[category] ?? category;
}

export function ImportanceBadge({ importance }: { importance: string }) {
  const variant =
    importance === "CRITICAL" ? "destructive" : importance === "HIGH" ? "default" : "outline";
  return <Badge variant={variant}>{importance}</Badge>;
}

export const LANGUAGE_LABELS: Record<string, string> = {
  python: "Python",
  javascript: "JavaScript",
  typescript: "TypeScript",
  java: "Java",
  go: "Go",
  php: "PHP",
  csharp: "C#",
  ruby: "Ruby",
  rust: "Rust",
  kotlin: "Kotlin",
  swift: "Swift",
  configuration: "Configuration",
};

export function languageLabel(language: string): string {
  return LANGUAGE_LABELS[language.toLowerCase()] ?? language;
}

export function confidenceClasses(level: string): string {
  switch (level) {
    case "high":
      return "bg-emerald-500/10 text-emerald-700 ring-emerald-600/20 dark:text-emerald-300";
    case "medium":
      return "bg-amber-500/10 text-amber-700 ring-amber-600/25 dark:text-amber-300";
    default:
      return "bg-muted text-muted-foreground ring-border";
  }
}
