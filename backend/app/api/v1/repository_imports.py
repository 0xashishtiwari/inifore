"""Repository import endpoints (authenticated).

- ``POST /github/repositories/{id}/imports`` — resolve + pin the branch
  head SHA via GitHub, persist a PENDING job, queue the Celery clone.
  Returns 202 with the job, or 200 with the already-active job when an
  import for the same repository+commit is in flight.
- ``GET /github/repositories/{id}/imports/latest`` — latest COMPLETED
  import for the repository.
- ``GET /github/repositories/{id}/imports/{import_id}`` — one job's
  status.

Routes are plain ``def`` (blocking DB/GitHub work in the threadpool).
Cloning never happens in-request. Responses never expose filesystem
paths, workspace identifiers, Celery ids, or tokens.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user, get_github_client
from app.core.database import get_db
from app.models.repository_import import RepositoryImport
from app.models.user import User
from app.schemas.repository_imports import (
    RepositoryImportResponse,
    StartRepositoryImportRequest,
)
from app.services import repository_import_service as import_service
from app.workers.repository_import_tasks import import_repository

router = APIRouter(prefix="/github/repositories", tags=["repository-imports"])


def _to_response(job: RepositoryImport) -> RepositoryImportResponse:
    return RepositoryImportResponse.model_validate(job)


@router.post(
    "/{repository_id}/imports",
    response_model=RepositoryImportResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_repository_import(
    repository_id: UUID,
    request: StartRepositoryImportRequest,
    response: Response,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
    client: object = Depends(get_github_client),
) -> RepositoryImportResponse:
    """Start (or return the active) import for a repository at a pinned SHA."""
    try:
        job, created = import_service.create_repository_import(
            db,
            user=current_user,
            repository_id=repository_id,
            branch=request.branch,
            github_client=client,  # type: ignore[arg-type]
        )
    except import_service.RepositoryImportTargetNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found"
        ) from exc
    except import_service.ImportBranchUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except import_service.ImportGitHubNotConfigured as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)
        ) from exc
    except import_service.ImportGitHubRateLimited as exc:
        headers = (
            {"Retry-After": str(exc.retry_after_seconds)}
            if exc.retry_after_seconds
            else None
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="GitHub API rate limit exceeded; retry later",
            headers=headers,
        ) from exc
    except import_service.ImportGitHubUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)
        ) from exc
    finally:
        close = getattr(client, "close", None)
        if callable(close):
            close()

    if not created:
        # Idempotent duplicate: an import for this repository+commit is
        # already active; return it (200) instead of queueing a clone.
        response.status_code = status.HTTP_200_OK
        return _to_response(job)

    try:
        async_result = import_repository.delay(str(job.id))
    except Exception as exc:  # broker unreachable etc.
        import_service.mark_import_failed(
            db,
            job.id,
            "Could not queue the import task",
            clone_executor=_clone_executor_for_failure(),  # type: ignore[arg-type]
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not queue the import task; please retry",
        ) from exc

    job.celery_task_id = async_result.id
    db.commit()
    db.refresh(job)
    return _to_response(job)


def _clone_executor_for_failure() -> object:
    """Build a clone executor only for workspace cleanup on queue failure."""
    from app.core.config import get_settings
    from app.services.repository_clone_service import GitCloneExecutor

    return GitCloneExecutor(get_settings())


@router.get(
    "/{repository_id}/imports/latest",
    response_model=RepositoryImportResponse,
)
def get_latest_repository_import(
    repository_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> RepositoryImportResponse:
    """Return the latest successful import for a repository (404 if none)."""
    try:
        job = import_service.get_latest_successful_import(
            db, user_id=current_user.id, repository_id=repository_id
        )
    except import_service.RepositoryImportTargetNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    return _to_response(job)


@router.get(
    "/{repository_id}/imports/{import_id}",
    response_model=RepositoryImportResponse,
)
def get_repository_import_status(
    repository_id: UUID,
    import_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> RepositoryImportResponse:
    """Return one import job's status for an owned repository."""
    try:
        job = import_service.get_repository_import(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            import_id=import_id,
        )
    except import_service.RepositoryImportTargetNotFound as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)
        ) from exc
    return _to_response(job)
