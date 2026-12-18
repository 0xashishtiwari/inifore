"""Secure, SHA-pinned repository cloning into isolated workspaces.

Security model (see also the module README section "Known limitations"):

- The GitHub installation token is supplied through Git's credential
  store helper using a short-lived credentials file inside the managed
  imports root. It is **never** placed in the remote URL, in command
  line arguments visible in process listings, in logs, or in errors,
  and the file is deleted as soon as fetching finishes. The cloned
  repository's own ``.git/config`` therefore contains no credentials,
  and ``.git`` is removed entirely after checkout verification.
- All git commands run via ``subprocess`` with an argument list and
  ``shell=False`` — no shell interpolation anywhere.
- Hooks are disabled for every git invocation
  (``-c core.hooksPath=<empty dir>``) and the ``ext::`` transport (a
  command-execution vector) is explicitly disallowed. Submodules are
  never initialized (``git submodule update`` is never run).
- The remote URL is built by callers only from validated
  ``owner/repo`` segments; this service additionally rejects URLs with
  embedded credentials/userinfo, whitespace/control characters, a
  leading ``-`` (option injection), or a non-HTTPS scheme (local
  filesystem paths are accepted for tests/local transports).
- Workspace identifiers are generated server-side (uuid hex) and
  strictly validated; resolved paths must stay inside the imports
  root (path-traversal guard). User input is never used as a path.
- Every git command has a timeout. After checkout, an exact
  ``rev-parse HEAD`` comparison proves the pinned commit is checked
  out, ``.git`` is deleted, and the source is measured (without
  following symlinks) against configurable size/file-count limits.
- Failed clones always clean up their workspace.
"""

import os
import re
import shutil
import subprocess
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol
from urllib.parse import urlparse

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_SHA_RE = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")
_WORKSPACE_ID_RE = re.compile(r"[0-9a-f]{32}")
_USERNAME = "x-access-token"


class CloneError(Exception):
    """Base class for clone failures (messages never contain secrets)."""


class CloneFailedError(CloneError):
    """Permanent clone failure (bad URL/SHA, git error, missing git)."""


class CloneTimeoutError(CloneError):
    """A git command exceeded its timeout (treated as transient)."""


class CommitShaMismatchError(CloneFailedError):
    """Checked-out HEAD does not match the pinned commit SHA."""


class ImportLimitsExceededError(CloneFailedError):
    """Cloned source exceeds the configured size/file-count limits."""


class InvalidWorkspaceIdError(ValueError):
    """Workspace identifier failed strict validation."""


@dataclass(frozen=True)
class CloneResult:
    """Outcome of a successful clone."""

    workspace_id: str
    workspace_path: Path
    file_count: int
    size_bytes: int


class GitRunner(Protocol):
    """Seam over subprocess execution (faked in unit tests)."""

    def __call__(
        self,
        args: list[str],
        *,
        cwd: Path | None,
        env: dict[str, str],
        timeout: int,
    ) -> subprocess.CompletedProcess[str]:
        """Run one git command without a shell; return its result."""


def _default_runner(
    args: list[str],
    *,
    cwd: Path | None,
    env: dict[str, str],
    timeout: int,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        args,
        cwd=str(cwd) if cwd is not None else None,
        env=env,
        timeout=timeout,
        shell=False,
        capture_output=True,
        text=True,
        check=False,
    )


def validate_commit_sha(sha: str) -> str:
    """Return the normalized (lowercase) SHA or raise CloneFailedError."""
    normalized = sha.strip().lower()
    if not _SHA_RE.fullmatch(normalized):
        raise CloneFailedError("Invalid commit SHA supplied for import")
    return normalized


def validate_clone_url(url: str) -> str:
    """Reject unsafe clone URLs (credentials, option injection, schemes)."""
    if not url or url.strip() != url or any(ord(c) < 32 or c.isspace() for c in url):
        raise CloneFailedError("Invalid repository clone URL")
    if url.startswith("-"):
        raise CloneFailedError("Invalid repository clone URL")
    # Block transport schemes such as ext:: outright (defense in depth
    # alongside protocol.ext.allow=never). Single-letter schemes are
    # Windows drive paths (C:\…) used by local transports in tests.
    scheme_match = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", url)
    if scheme_match and not url.startswith("https://"):
        scheme = scheme_match.group(1)
        rest = url[len(scheme) + 1 :]
        if not (len(scheme) == 1 and rest.startswith(("\\", "/"))):
            raise CloneFailedError("Invalid repository clone URL")
    if "://" in url:
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.username or parsed.password:
            raise CloneFailedError("Invalid repository clone URL")
        if parsed.hostname is None:
            raise CloneFailedError("Invalid repository clone URL")
    return url


def remove_tree(path: Path) -> None:
    """Remove a tree even when git left read-only object files (Windows)."""

    def _onerror(func: object, target: str, _exc: object) -> None:
        try:
            os.chmod(target, 0o700)
            func(target)  # type: ignore[operator]
        except OSError:
            pass

    if path.exists():
        shutil.rmtree(path, ignore_errors=False, onerror=_onerror)


class GitCloneExecutor:
    """Real git-backed executor implementing the secure clone strategy."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        runner: GitRunner | None = None,
        git_executable: str = "git",
    ) -> None:
        self._settings = settings or get_settings()
        self._runner = runner or _default_runner
        self._git = git_executable

    # -- workspace management -------------------------------------------

    @property
    def root(self) -> Path:
        return self._settings.repository_imports_root

    def new_workspace_id(self) -> str:
        return uuid.uuid4().hex

    def workspace_path(self, workspace_id: str) -> Path:
        """Resolve a workspace id to a path guaranteed inside the root."""
        if not _WORKSPACE_ID_RE.fullmatch(workspace_id):
            raise InvalidWorkspaceIdError("Invalid workspace identifier")
        root = self.root.resolve()
        path = (root / workspace_id).resolve()
        if path.parent != root:
            raise InvalidWorkspaceIdError("Invalid workspace identifier")
        return path

    def cleanup(self, workspace_id: str) -> None:
        """Remove a workspace directory (idempotent, traversal-safe)."""
        try:
            path = self.workspace_path(workspace_id)
        except InvalidWorkspaceIdError:
            logger.warning("Refusing cleanup for invalid workspace id")
            return
        remove_tree(path)

    # -- measuring --------------------------------------------------------

    def measure_workspace(self, path: Path) -> tuple[int, int]:
        """Count files/size under ``path`` without following symlinks.

        Symlinked directories are not descended into; symlinks
        themselves count as one file with their ``lstat`` size.
        Raises ImportLimitsExceededError past the configured limits.
        """
        max_files = self._settings.repository_import_max_files
        max_size = self._settings.repository_import_max_size_bytes
        file_count = 0
        total_size = 0
        stack = [path]
        while stack:
            directory = stack.pop()
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(Path(entry.path))
                        continue
                    # Files and symlinks (to anything) are counted,
                    # never followed.
                    file_count += 1
                    total_size += entry.stat(follow_symlinks=False).st_size
                    if file_count > max_files or total_size > max_size:
                        raise ImportLimitsExceededError(
                            "Repository source exceeds the import "
                            "size/file-count limits"
                        )
        return file_count, total_size

    # -- cloning ----------------------------------------------------------

    def clone(
        self,
        *,
        clone_url: str,
        commit_sha: str,
        access_token: str | None,
        workspace_id: str,
    ) -> CloneResult:
        """Clone ``clone_url`` and check out exactly ``commit_sha``.

        On any failure the workspace is removed and a CloneError
        subclass is raised (CloneTimeoutError for timeouts).
        """
        sha = validate_commit_sha(commit_sha)
        url = validate_clone_url(clone_url)
        workspace = self.workspace_path(workspace_id)
        if workspace.exists():
            raise CloneFailedError("Import workspace already exists")

        root = self.root.resolve()
        root.mkdir(parents=True, exist_ok=True)
        hooks_off_dir = root / "_hooks_off"
        hooks_off_dir.mkdir(parents=True, exist_ok=True)
        credentials_file = root / f".creds-{workspace_id}"

        try:
            if access_token:
                self._write_credentials_file(credentials_file, url, access_token)
            env = self._subprocess_env()
            base_args = self._base_git_args(
                hooks_off_dir, credentials_file, bool(access_token)
            )
            timeout = self._settings.repository_clone_timeout_seconds

            self._run_step(
                [*base_args, "init", "--quiet", str(workspace)],
                cwd=root,
                env=env,
                timeout=timeout,
                step="init",
            )
            self._run_step(
                [*base_args, "remote", "add", "origin", url],
                cwd=workspace,
                env=env,
                timeout=timeout,
                step="remote-add",
            )

            self._try_fetch_sha(base_args, workspace, env, timeout, sha)
            if not self._try_checkout(base_args, workspace, env, timeout, sha):
                # Server refused the direct SHA fetch (or shallow fetch
                # missed the commit): fall back to a full fetch, then
                # retry the checkout exactly once.
                self._run_step(
                    [*base_args, "fetch", "--quiet", "origin"],
                    cwd=workspace,
                    env=env,
                    timeout=timeout,
                    step="fetch-full",
                )
                if not self._try_checkout(base_args, workspace, env, timeout, sha):
                    raise CloneFailedError("Could not check out the pinned commit SHA")

            head = (
                self._run_step(
                    [*base_args, "rev-parse", "HEAD"],
                    cwd=workspace,
                    env=env,
                    timeout=timeout,
                    step="rev-parse",
                )
                .stdout.strip()
                .lower()
            )
            if head != sha:
                raise CommitShaMismatchError(
                    "Checked-out commit does not match the pinned SHA"
                )

            # Source-only workspace for the future scanner: drop the
            # VCS metadata (and any git config/hooks surface) entirely.
            remove_tree(workspace / ".git")

            file_count, size_bytes = self.measure_workspace(workspace)
            return CloneResult(
                workspace_id=workspace_id,
                workspace_path=workspace,
                file_count=file_count,
                size_bytes=size_bytes,
            )
        except CloneError:
            remove_tree(workspace)
            raise
        except OSError as exc:
            remove_tree(workspace)
            raise CloneFailedError("Repository clone failed") from exc
        finally:
            credentials_file.unlink(missing_ok=True)

    # -- internals ----------------------------------------------------------

    def _write_credentials_file(self, path: Path, clone_url: str, token: str) -> None:
        host = urlparse(clone_url).hostname or "github.com"
        path.write_text(f"https://{_USERNAME}:{token}@{host}\n", encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass  # best-effort on platforms without POSIX modes

    def _base_git_args(
        self, hooks_off_dir: Path, credentials_file: Path, use_credentials: bool
    ) -> list[str]:
        args = [
            self._git,
            "-c",
            f"core.hooksPath={hooks_off_dir}",
            # Block the ext:: transport primitive (command execution).
            "-c",
            "protocol.ext.allow=never",
        ]
        if use_credentials:
            # Passed via -c (not persisted in .git/config). The file
            # path is not secret; its contents are, and it is deleted
            # immediately after fetching.
            args += ["-c", f"credential.helper=store --file={credentials_file}"]
        return args

    @staticmethod
    def _subprocess_env() -> dict[str, str]:
        env = dict(os.environ)
        # Never inherit caller git state; never prompt (fail instead).
        for key in (
            "GIT_DIR",
            "GIT_WORK_TREE",
            "GIT_INDEX_FILE",
            "GIT_OBJECT_DIRECTORY",
        ):
            env.pop(key, None)
        env["GIT_TERMINAL_PROMPT"] = "0"
        env["GIT_CONFIG_NOSYSTEM"] = "1"
        return env

    def _try_fetch_sha(
        self,
        base_args: list[str],
        workspace: Path,
        env: dict[str, str],
        timeout: int,
        sha: str,
    ) -> bool:
        """Best-effort depth-1 fetch of the pinned SHA; False = fallback needed."""
        result = self._run_raw(
            [*base_args, "fetch", "--quiet", "--depth=1", "origin", sha],
            cwd=workspace,
            env=env,
            timeout=timeout,
        )
        return result.returncode == 0

    def _try_checkout(
        self,
        base_args: list[str],
        workspace: Path,
        env: dict[str, str],
        timeout: int,
        sha: str,
    ) -> bool:
        result = self._run_raw(
            [*base_args, "checkout", "--quiet", "--detach", sha],
            cwd=workspace,
            env=env,
            timeout=timeout,
        )
        return result.returncode == 0

    def _run_step(
        self,
        args: list[str],
        *,
        cwd: Path,
        env: dict[str, str],
        timeout: int,
        step: str,
    ) -> subprocess.CompletedProcess[str]:
        result = self._run_raw(args, cwd=cwd, env=env, timeout=timeout)
        if result.returncode != 0:
            # Log step + exit code only: stderr is never logged or
            # persisted (it could echo remotes/paths).
            logger.warning(
                "Git command failed",
                extra={"git_step": step, "returncode": result.returncode},
            )
            raise CloneFailedError(f"Repository clone failed during {step}")
        return result

    def _run_raw(
        self, args: list[str], *, cwd: Path, env: dict[str, str], timeout: int
    ) -> subprocess.CompletedProcess[str]:
        try:
            return self._runner(args, cwd=cwd, env=env, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise CloneTimeoutError("Repository clone timed out") from exc
        except FileNotFoundError as exc:
            raise CloneFailedError("Git executable is not available") from exc
