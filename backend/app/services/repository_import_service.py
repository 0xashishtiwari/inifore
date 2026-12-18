"""Repository import jobs: resolution, creation, and execution.

Two phases:

- **Create** (request time, :func:`create_repository_import`): verify the
  repository belongs to the authenticated user under one of their
  installations, verify GitHub still exposes it to that installation,
  resolve the branch head to a pinned commit SHA, deduplicate against
  active imports, persist a ``PENDING`` job, and let the route queue
  the Celery task. No cloning happens in the request.
- **Execute** (worker time, :func:`execute_repository_import`): claim
  the job (``PENDING → PROCESSING``), mint a *fresh* installation
  token in the worker, clone at the pinned SHA via the clone service,
  and record ``COMPLETED``/``FAILED`` with sanitized errors. Transient
  failures reset the job to ``PENDING`` and raise
  :class:`TransientImportError` so Celery can retry; permanent
  failures clean up the workspace and are terminal.
"""

import re
from collections.abc import Callable
from datetime import UTC, datetime
from urllib.parse import quote
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.adapters.github_client import (
    GitHubAPIError,
    GitHubClient,
    GitHubRateLimitError,
)
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.github_installation import GitHubInstallation
from app.models.repository import Repository
from app.models.repository_import import RepositoryImport, RepositoryImportStatus
from app.models.user import User
from app.services.github_auth_service import GitHubAppConfigError
from app.services.repository_clone_service import (
    CloneError,
    CloneFailedError,
    CloneTimeoutError,
    CommitShaMismatchError,
    GitCloneExecutor,
    ImportLimitsExceededError,
    validate_clone_url,
    validate_commit_sha,
)

logger = get_logger(__name__)

_SEGMENT_RE = re.compile(r"[A-Za-z0-9_.\-]+")


# --- Domain errors (mapped to HTTP statuses by the route) -------------------


class RepositoryImportTargetNotFound(LookupError):
    """Repository/import does not exist for this user (404)."""


class ImportBranchUnavailable(ValueError):
    """No branch was supplied and the repository has no default branch (400)."""


class ImportGitHubNotConfigured(RuntimeError):
    """GitHub App is not configured on the server (503)."""


class ImportGitHubUnavailable(RuntimeError):
    """GitHub API failed in a way the caller should surface as 502."""


class ImportGitHubRateLimited(RuntimeError):
    """GitHub rate limit hit (429); carries Retry-After seconds if known."""

    def __init__(self, retry_after_seconds: int | None = None) -> None:
        super().__init__("GitHub API rate limit exceeded")
        self.retry_after_seconds = retry_after_seconds


class TransientImportError(RuntimeError):
    """Retryable execution failure; the job has been reset to PENDING."""


# --- Helpers ------------------------------------------------------------------


def build_clone_url(settings: Settings, full_name: str) -> str:
    """Build the clone URL from validated ``owner/repo`` segments only."""
    parts = full_name.split("/")
    if len(parts) != 2 or not all(_SEGMENT_RE.fullmatch(p) for p in parts):
        raise CloneFailedError("Invalid repository name for cloning")
    owner, repo = parts
    base = settings.github_web_base_url.rstrip("/")
    url = f"{base}/{quote(owner, safe='')}/{quote(repo, safe='')}.git"
    return validate_clone_url(url)


def load_owned_repository(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID,
    require_accessible: bool = True,
) -> Repository:
    """Load a repository owned by ``user_id`` or raise NotFound.

    Inaccessible (access revoked) repositories are treated as not
    found, which avoids leaking cross-user/revoked state. For status
    reads of already-created jobs, pass ``require_accessible=False``.
    """
    conditions = [Repository.id == repository_id, Repository.user_id == user_id]
    if require_accessible:
        conditions.append(Repository.is_accessible.is_(True))
    repository = db.scalar(select(Repository).where(*conditions))
    if repository is None:
        raise RepositoryImportTargetNotFound("Repository not found")
    return repository


def _active_import_query(repository_id: UUID, commit_sha: str):
    return select(RepositoryImport).where(
        RepositoryImport.repository_id == repository_id,
        RepositoryImport.commit_sha == commit_sha,
        RepositoryImport.status.in_(RepositoryImportStatus.ACTIVE),
    )


def _map_github_error(exc: Exception) -> RuntimeError:
    """Map GitHub client errors to import-domain errors (no secrets)."""
    if isinstance(exc, GitHubAppConfigError):
        return ImportGitHubNotConfigured("GitHub App is not configured on the server")
    if isinstance(exc, GitHubRateLimitError):
        return ImportGitHubRateLimited(exc.retry_after_seconds)
    if isinstance(exc, GitHubAPIError):
        return ImportGitHubUnavailable("GitHub API request failed")
    return ImportGitHubUnavailable("GitHub API request failed")


def _close_quietly(client: object) -> None:
    close = getattr(client, "close", None)
    if callable(close):
        close()


# --- Phase 1: resolve + create (request time) ---------------------------------


def create_repository_import(
    db: Session,
    *,
    user: User,
    repository_id: UUID,
    branch: str | None,
    github_client: GitHubClient,
    settings: Settings | None = None,
) -> tuple[RepositoryImport, bool]:
    """Validate access, pin the branch head SHA, and create a PENDING job.

    Returns ``(job, created)``; ``created`` is False when an active
    import for the same repository+commit already exists (the existing
    job is returned unchanged — no duplicate clone is queued).

    Raises:
        RepositoryImportTargetNotFound: Repo unknown to this user, not
            accessible, or no longer visible to the installation.
        ImportBranchUnavailable: No branch given and none recorded.
        ImportGitHubNotConfigured / ImportGitHubRateLimited /
        ImportGitHubUnavailable: GitHub-side failures.
    """
    settings = settings or get_settings()
    repository = load_owned_repository(
        db, user_id=user.id, repository_id=repository_id, require_accessible=True
    )
    installation = db.get(GitHubInstallation, repository.github_installation_id)
    if installation is None or installation.user_id != user.id:
        raise RepositoryImportTargetNotFound("Repository not found")

    resolved_branch = branch or repository.default_branch
    if not resolved_branch:
        raise ImportBranchUnavailable(
            "Repository has no default branch; specify a branch to import"
        )

    owner = repository.owner_login or repository.full_name.split("/")[0]
    repo_name = repository.name
    try:
        token = github_client.create_installation_access_token(
            installation.installation_id
        ).token
        info = github_client.get_repository(owner, repo_name, access_token=token)
        if info.github_repo_id != repository.github_repo_id:
            raise RepositoryImportTargetNotFound("Repository not found")
        raw_sha = github_client.get_branch_head_sha(
            owner, repo_name, resolved_branch, access_token=token
        )
    except RepositoryImportTargetNotFound:
        raise
    except (GitHubAppConfigError, GitHubRateLimitError, GitHubAPIError) as exc:
        if isinstance(exc, GitHubAPIError) and exc.status_code == 404:
            # GitHub says the installation can no longer see it.
            raise RepositoryImportTargetNotFound("Repository not found") from exc
        raise _map_github_error(exc) from exc

    try:
        commit_sha = validate_commit_sha(raw_sha)
    except CloneFailedError as exc:
        raise ImportGitHubUnavailable("GitHub returned an invalid commit SHA") from exc

    existing = db.scalar(_active_import_query(repository.id, commit_sha))
    if existing is not None:
        return existing, False

    job = RepositoryImport(
        repository_id=repository.id,
        user_id=user.id,
        status=RepositoryImportStatus.PENDING,
        branch=resolved_branch,
        commit_sha=commit_sha,
    )
    db.add(job)
    try:
        db.commit()
    except IntegrityError:
        # Lost a race with a concurrent create: the partial unique
        # index kept exactly one active import. Return the winner.
        db.rollback()
        winner = db.scalar(_active_import_query(repository.id, commit_sha))
        if winner is not None:
            return winner, False
        raise
    db.refresh(job)
    return job, True


def get_repository_import(
    db: Session, *, user_id: UUID, repository_id: UUID, import_id: UUID
) -> RepositoryImport:
    """Load one import job owned by the user (404 otherwise)."""
    load_owned_repository(
        db, user_id=user_id, repository_id=repository_id, require_accessible=False
    )
    job = db.scalar(
        select(RepositoryImport).where(
            RepositoryImport.id == import_id,
            RepositoryImport.repository_id == repository_id,
            RepositoryImport.user_id == user_id,
        )
    )
    if job is None:
        raise RepositoryImportTargetNotFound("Import not found")
    return job


def get_latest_successful_import(
    db: Session, *, user_id: UUID, repository_id: UUID
) -> RepositoryImport:
    """Load the most recent COMPLETED import for a repository (404 if none)."""
    load_owned_repository(
        db, user_id=user_id, repository_id=repository_id, require_accessible=False
    )
    job = db.scalar(
        select(RepositoryImport)
        .where(
            RepositoryImport.repository_id == repository_id,
            RepositoryImport.user_id == user_id,
            RepositoryImport.status == RepositoryImportStatus.COMPLETED,
        )
        .order_by(
            RepositoryImport.completed_at.desc(),
            RepositoryImport.created_at.desc(),
            RepositoryImport.updated_at.desc(),
            RepositoryImport.id.desc(),
        )
        .limit(1)
    )
    if job is None:
        raise RepositoryImportTargetNotFound("No successful import found")
    return job


# --- Phase 2: execute (worker time) -------------------------------------------


def _fail_job(
    db: Session,
    job: RepositoryImport,
    message: str,
    *,
    clone_executor: GitCloneExecutor,
) -> RepositoryImport:
    """Terminally fail a job, clean its workspace, persist sanitized error."""
    if job.workspace_id:
        clone_executor.cleanup(job.workspace_id)
    job.status = RepositoryImportStatus.FAILED
    job.error_message = message[:500]
    job.completed_at = datetime.now(UTC)
    db.commit()
    db.refresh(job)
    return job


def _reset_to_pending(db: Session, job: RepositoryImport) -> None:
    """Reset for Celery retry (transient failures only)."""
    job.status = RepositoryImportStatus.PENDING
    job.started_at = None
    db.commit()


def mark_import_failed(
    db: Session,
    import_id: UUID,
    message: str,
    *,
    clone_executor: GitCloneExecutor,
) -> RepositoryImport | None:
    """Fail a job by id (used when Celery retries are exhausted)."""
    job = db.get(RepositoryImport, import_id)
    if job is None or job.status in (
        RepositoryImportStatus.COMPLETED,
        RepositoryImportStatus.FAILED,
    ):
        return job
    return _fail_job(db, job, message[:500], clone_executor=clone_executor)


def _is_transient_github_error(exc: GitHubAPIError) -> bool:
    return exc.status_code is None or exc.status_code >= 500


def execute_repository_import(
    db: Session,
    import_id: UUID,
    *,
    github_client_factory: Callable[[], GitHubClient],
    clone_executor: GitCloneExecutor,
    settings: Settings | None = None,
) -> RepositoryImport | None:
    """Run one import job to completion/failure (see module docstring).

    Returns the job (or None if it vanished). Raises
    TransientImportError after resetting the job to PENDING when a
    retryable failure (timeout, GitHub 5xx/rate-limit) occurred.
    """
    settings = settings or get_settings()
    job = db.get(RepositoryImport, import_id)
    if job is None:
        logger.warning("Import job not found", extra={"import_id": str(import_id)})
        return None
    if job.status in (RepositoryImportStatus.COMPLETED, RepositoryImportStatus.FAILED):
        return job
    if job.status == RepositoryImportStatus.PROCESSING:
        # A concurrent execution already claimed it, or a previous
        # worker died mid-clone (stale jobs need a reaper — see README
        # limitations). Never run two clones for one job.
        return job

    claimed = db.execute(
        update(RepositoryImport)
        .where(
            RepositoryImport.id == job.id,
            RepositoryImport.status == RepositoryImportStatus.PENDING,
        )
        .values(
            status=RepositoryImportStatus.PROCESSING,
            started_at=datetime.now(UTC),
            error_message=None,
        )
    )
    db.commit()
    if claimed.rowcount != 1:
        db.refresh(job)
        return job
    db.refresh(job)

    repository = db.get(Repository, job.repository_id)
    installation = (
        db.get(GitHubInstallation, repository.github_installation_id)
        if repository is not None
        else None
    )
    if repository is None or installation is None:
        return _fail_job(
            db,
            job,
            "Repository or installation no longer exists",
            clone_executor=clone_executor,
        )

    # Fresh installation token, minted in the worker (never stored).
    client = github_client_factory()
    try:
        access_token = client.create_installation_access_token(
            installation.installation_id
        ).token
    except GitHubAppConfigError:
        return _fail_job(
            db,
            job,
            "GitHub App is not configured on the server",
            clone_executor=clone_executor,
        )
    except GitHubRateLimitError:
        _reset_to_pending(db, job)
        raise TransientImportError("GitHub API rate limit exceeded") from None
    except GitHubAPIError as exc:
        if _is_transient_github_error(exc):
            _reset_to_pending(db, job)
            raise TransientImportError("GitHub API unavailable") from exc
        return _fail_job(
            db,
            job,
            "GitHub rejected the installation token request",
            clone_executor=clone_executor,
        )
    finally:
        _close_quietly(client)

    workspace_id = clone_executor.new_workspace_id()
    job.workspace_id = workspace_id
    db.commit()

    try:
        clone_url = build_clone_url(settings, repository.full_name)
        result = clone_executor.clone(
            clone_url=clone_url,
            commit_sha=job.commit_sha,
            access_token=access_token,
            workspace_id=workspace_id,
        )
    except CloneTimeoutError as exc:
        clone_executor.cleanup(workspace_id)
        _reset_to_pending(db, job)
        raise TransientImportError("Repository clone timed out") from exc
    except CommitShaMismatchError:
        return _fail_job(
            db,
            job,
            "Checked-out commit did not match the pinned SHA",
            clone_executor=clone_executor,
        )
    except ImportLimitsExceededError:
        return _fail_job(
            db,
            job,
            "Repository exceeds the import size/file-count limits",
            clone_executor=clone_executor,
        )
    except CloneError:
        return _fail_job(
            db, job, "Repository clone failed", clone_executor=clone_executor
        )
    except Exception:  # noqa: BLE001 - terminal guard; never leak internals
        logger.warning("Unexpected import failure", extra={"import_id": str(job.id)})
        return _fail_job(
            db,
            job,
            "Repository import failed unexpectedly",
            clone_executor=clone_executor,
        )

    job.status = RepositoryImportStatus.COMPLETED
    job.workspace_id = result.workspace_id
    job.file_count = result.file_count
    job.size_bytes = result.size_bytes
    job.error_message = None
    job.completed_at = datetime.now(UTC)
    db.commit()
    db.refresh(job)
    logger.info(
        "Repository import completed",
        extra={
            "import_id": str(job.id),
            "repository_id": str(job.repository_id),
            "file_count": result.file_count,
        },
    )
    return job


def count_active_imports(db: Session, repository_id: UUID) -> int:
    """Count active imports (diagnostics/tests)."""
    return (
        db.scalar(
            select(func.count())
            .select_from(RepositoryImport)
            .where(
                RepositoryImport.repository_id == repository_id,
                RepositoryImport.status.in_(RepositoryImportStatus.ACTIVE),
            )
        )
        or 0
    )
