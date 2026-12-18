"""Safe workspace traversal: exclusions, limits, symlink boundaries.

Repositories are untrusted input.  Traversal never follows symlinks,
never reads outside the workspace root, and enforces configurable
file-count / file-size / total-size / time limits.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_EXCLUDED_DIRS = frozenset(
    {
        ".git",
        ".hg",
        ".svn",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
        "coverage",
        "vendor",
        "target",
        "bin",
        "obj",
        ".next",
        ".turbo",
        ".idea",
        ".tox",
        ".mypy_cache",
        ".pytest_cache",
        ".eggs",
        "htmlcov",
    }
)

MANIFEST_NAMES = frozenset(
    {
        "requirements.txt",
        "pyproject.toml",
        "poetry.lock",
        "pipfile",
        "pipfile.lock",
        "package.json",
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "go.mod",
        "go.sum",
        "composer.json",
        "composer.lock",
        "gemfile",
        "gemfile.lock",
        "cargo.toml",
        "cargo.lock",
        "pom.xml",
        "build.gradle",
        "build.gradle.kts",
        ".env.example",
        ".env.sample",
        ".env.template",
    }
)

# Real credential files are never even opened for content analysis.
SKIPPED_SECRET_FILES = frozenset({".env", ".env.local", ".env.production"})
# Any other ``.env.*`` variant is likewise a real env file unless it is
# an explicit template/sample (handled as a manifest below).
ENV_TEMPLATE_FILES = frozenset({".env.example", ".env.sample", ".env.template"})
SKIPPED_SECRET_SUFFIXES = frozenset(
    {".pem", ".key", ".p12", ".pfx", ".keystore", ".jks"}
)
# Config files (non-manifest) analyzed for URL-valued settings: TOML,
# INI/properties, XML, Terraform.  Without this they fell into the
# undetected-source bucket and were never read at all.
CONFIG_SUFFIXES = frozenset(
    {".toml", ".ini", ".cfg", ".conf", ".properties", ".xml", ".tf", ".tfvars"}
)


class ScanLimitExceeded(RuntimeError):
    """A configured scan limit (size/count/time) was exceeded."""


class WorkspaceError(ValueError):
    """Workspace path is missing, not a directory, or escapes its root."""


@dataclass(frozen=True)
class ScannerConfig:
    """Limits and exclusions for one scan."""

    excluded_dirs: frozenset[str] = DEFAULT_EXCLUDED_DIRS
    max_file_size_bytes: int = 1_000_000
    max_files: int = 10_000
    max_total_size_bytes: int = 100 * 1024 * 1024
    timeout_seconds: float = 120.0
    extra_excluded_dirs: frozenset[str] = frozenset()
    # Operator-configured first-party domains (bare hostnames).
    first_party_domains: frozenset[str] = frozenset()

    @property
    def all_excluded_dirs(self) -> frozenset[str]:
        return self.excluded_dirs | self.extra_excluded_dirs


@dataclass
class DiscoveredFiles:
    """Result of traversal (paths are absolute, inside the workspace)."""

    source_files: list[Path] = field(default_factory=list)
    manifests: list[Path] = field(default_factory=list)
    files_skipped: int = 0
    skip_reasons: dict[str, int] = field(default_factory=dict)
    total_bytes: int = 0
    deadline: float | None = None

    def check_timeout(self, config: ScannerConfig) -> None:
        if self.deadline is not None and time.monotonic() >= self.deadline:
            raise ScanLimitExceeded("Repository scan timed out")

    def skip(self, reason: str) -> None:
        self.files_skipped += 1
        self.skip_reasons[reason] = self.skip_reasons.get(reason, 0) + 1


def validate_workspace(workspace: Path) -> Path:
    """Resolve and validate a workspace directory (no symlink escape)."""
    resolved = workspace.resolve()
    if not resolved.exists() or not resolved.is_dir():
        raise WorkspaceError("Repository workspace is not available")
    return resolved


def discover_files(workspace: Path, config: ScannerConfig) -> DiscoveredFiles:
    """Walk ``workspace`` safely and classify source/manifest files.

    Symlinked directories are not descended and symlinked files are
    skipped, so content can never be pulled from outside the root.
    """
    root = validate_workspace(workspace)
    result = DiscoveredFiles(deadline=time.monotonic() + config.timeout_seconds)
    excluded = config.all_excluded_dirs
    stack: list[Path] = [root]
    seen_count = 0

    while stack:
        if seen_count % 200 == 0:
            result.check_timeout(config)
        directory = stack.pop()
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            result.skip("unreadable_directory")
            continue
        for entry in entries:
            seen_count += 1
            if seen_count > config.max_files * 4:
                raise ScanLimitExceeded("Repository scan file limit exceeded")
            if entry.is_symlink():
                result.skip("symlink")
                continue
            if entry.is_dir():
                if entry.name in excluded:
                    result.skip("excluded_directory")
                    continue
                # Belt and braces: the resolved dir must stay in-root.
                try:
                    entry.resolve().relative_to(root)
                except ValueError:
                    result.skip("outside_workspace")
                    continue
                stack.append(entry)
                continue
            if not entry.is_file():
                result.skip("not_a_file")
                continue

            name_lower = entry.name.lower()
            if name_lower in SKIPPED_SECRET_FILES or (
                name_lower.startswith(".env.")
                and name_lower not in ENV_TEMPLATE_FILES
            ):
                result.skip("secret_file")
                continue
            if entry.suffix.lower() in SKIPPED_SECRET_SUFFIXES:
                result.skip("secret_file")
                continue
            try:
                size = entry.stat().st_size
            except OSError:
                result.skip("unreadable_file")
                continue
            if size > config.max_file_size_bytes:
                result.skip("file_too_large")
                continue
            result.total_bytes += size
            if result.total_bytes > config.max_total_size_bytes:
                raise ScanLimitExceeded("Repository scan total size limit exceeded")
            if len(result.source_files) + len(result.manifests) >= config.max_files:
                raise ScanLimitExceeded("Repository scan file limit exceeded")

            if (
                name_lower in MANIFEST_NAMES
                or name_lower.endswith(".csproj")
                or entry.suffix.lower() in CONFIG_SUFFIXES
            ):
                result.manifests.append(entry)
            elif name_lower.endswith((".yaml", ".yml", ".json")):
                # Generic config files are analyzed by the config analyzer,
                # but only a bounded number to avoid scanning data blobs.
                if len(result.manifests) < config.max_files:
                    result.manifests.append(entry)
            else:
                result.source_files.append(entry)
    result.source_files.sort(key=lambda p: str(p).lower())
    result.manifests.sort(key=lambda p: str(p).lower())
    return result


def read_source_text(
    path: Path, config: ScannerConfig, discovered: DiscoveredFiles
) -> str | None:
    """Read a discovered file as text; ``None`` means binary/unreadable."""
    discovered.check_timeout(config)
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if b"\x00" in raw[:8192]:
        return None  # binary content
    return raw.decode("utf-8", errors="replace")
