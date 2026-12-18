"""Language detection from extensions, manifests, and project structure.

Detection is deliberately separate from support: a language is only
*supported* when a registered adapter exists for it.  Recognizing
``.rs`` files makes Rust *detected*, never *scanned*.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# Canonical language identifiers used everywhere in findings/reports.
EXTENSION_LANGUAGES: dict[str, str] = {
    ".py": "python",
    ".pyi": "python",
    ".js": "javascript",
    ".mjs": "javascript",
    ".cjs": "javascript",
    ".jsx": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".mts": "typescript",
    ".cts": "typescript",
    ".vue": "vue",
    ".svelte": "svelte",
    ".java": "java",
    ".go": "go",
    ".php": "php",
    ".cs": "csharp",
    ".rb": "ruby",
    ".rs": "rust",
    ".kt": "kotlin",
    ".kts": "kotlin",
    ".swift": "swift",
    ".c": "c",
    ".h": "c",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".cxx": "cpp",
    ".c++": "cpp",
    ".hpp": "cpp",
    ".hxx": "cpp",
    ".hh": "cpp",
    ".m": "objc",
    ".mm": "objc",
    ".sh": "shell",
    ".bash": "shell",
    ".zsh": "shell",
    ".ps1": "powershell",
    ".html": "html",
    ".htm": "html",
    ".dart": "dart",
    ".scala": "scala",
    ".sc": "scala",
    ".lua": "lua",
    ".pl": "perl",
    ".pm": "perl",
    ".ex": "elixir",
    ".exs": "elixir",
    ".erl": "erlang",
    ".hs": "haskell",
    ".ml": "ocaml",
    ".mli": "ocaml",
    ".r": "r",
    ".jl": "julia",
    ".elm": "elm",
    ".tf": "terraform",
}

# Aliases accepted in user filters / manifest hints, mapped to canonical ids.
LANGUAGE_ALIASES: dict[str, str] = {
    "c#": "csharp",
    "c-sharp": "csharp",
    "cs": "csharp",
    "js": "javascript",
    "ts": "typescript",
    "py": "python",
    "golang": "go",
    "rb": "ruby",
    "rs": "rust",
    "kt": "kotlin",
}

# Extensionless build/script entry points that routinely contain
# outbound calls (curl/wget in CI, docker build secrets aside).
SPECIAL_FILENAMES: dict[str, str] = {
    "dockerfile": "dockerfile",
    "makefile": "makefile",
    "gnumakefile": "makefile",
    "jenkinsfile": "shell",
    "cmakelists.txt": "cmake",
}

MANIFEST_LANGUAGES: dict[str, str] = {
    "go.mod": "go",
    "pom.xml": "java",
    "build.gradle": "java",
    "build.gradle.kts": "kotlin",
    "composer.json": "php",
    "gemfile": "ruby",
    "cargo.toml": "rust",
    "package.swift": "swift",
}


def normalize_language(value: str | None) -> str | None:
    """Normalize a user-supplied language filter to a canonical id."""
    if not value:
        return None
    lowered = value.strip().lower()
    return LANGUAGE_ALIASES.get(lowered, lowered)


@dataclass(frozen=True)
class DetectedLanguage:
    """One source file classified by the detector."""

    language: str
    path: Path
    relative_path: str


@dataclass
class LanguageDetection:
    """Aggregate detection result for a workspace."""

    files: list[DetectedLanguage] = field(default_factory=list)
    by_language: dict[str, list[DetectedLanguage]] = field(default_factory=dict)
    manifest_languages: set[str] = field(default_factory=set)

    @property
    def languages(self) -> list[str]:
        return sorted(self.by_language)

    def counts(self) -> dict[str, int]:
        return {lang: len(files) for lang, files in sorted(self.by_language.items())}


class LanguageDetector:
    """Classify files; support is decided by the adapter registry."""

    def language_for_path(self, path: Path) -> str | None:
        special = SPECIAL_FILENAMES.get(path.name.lower())
        if special:
            return special
        suffix = path.suffix.lower()
        # Compound names such as Foo.csproj are manifests, not C# sources:
        # ".csproj" != ".cs", so suffix matching already excludes them.
        return EXTENSION_LANGUAGES.get(suffix)

    def detect(self, files: list[Path], workspace: Path) -> LanguageDetection:
        """Classify ``files`` (absolute paths inside ``workspace``)."""
        result = LanguageDetection()
        for path in files:
            language = self.language_for_path(path)
            if language is None:
                manifest_lang = MANIFEST_LANGUAGES.get(path.name.lower())
                if manifest_lang:
                    result.manifest_languages.add(manifest_lang)
                continue
            try:
                relative = path.resolve().relative_to(workspace.resolve())
            except ValueError:
                relative = Path(path.name)
            detected = DetectedLanguage(
                language=language, path=path, relative_path=relative.as_posix()
            )
            result.files.append(detected)
            result.by_language.setdefault(language, []).append(detected)
        return result


def language_counts_with_manifests(
    detection: LanguageDetection,
) -> dict[str, int]:
    """File counts per detected language (manifest-only langs included at 0)."""
    counts = detection.counts()
    for language in detection.manifest_languages:
        counts.setdefault(language, 0)
    return counts
