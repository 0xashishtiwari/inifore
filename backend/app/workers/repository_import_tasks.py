"""Celery task for repository imports (see repository_import_service).

The task is a thin wrapper: it opens a session, wires the real GitHub
client and clone executor, and delegates lifecycle handling to
:func:`execute_repository_import`. Transient failures are retried with
exponential backoff (job already reset to PENDING by the service);
when retries are exhausted the job is terminally FAILED with a
sanitized message.
"""

from uuid import UUID

from app.adapters.github_client import GitHubClient
from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.services import repository_import_service as import_service
from app.services.repository_clone_service import GitCloneExecutor
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


def _make_github_client() -> GitHubClient:
    return GitHubClient()


def _make_clone_executor() -> GitCloneExecutor:
    return GitCloneExecutor(get_settings())


@celery_app.task(
    name="app.workers.repository_import_tasks.import_repository",
    bind=True,
    max_retries=None,  # enforced manually from settings below
)
def import_repository(self, import_id: str) -> dict[str, str]:
    """Execute one repository import job by id (idempotent)."""
    settings = get_settings()
    job_uuid = UUID(import_id)
    clone_executor = _make_clone_executor()
    db = SessionLocal()
    try:
        job = import_service.execute_repository_import(
            db,
            job_uuid,
            github_client_factory=_make_github_client,
            clone_executor=clone_executor,
            settings=settings,
        )
    except import_service.TransientImportError as exc:
        retries = self.request.retries
        if retries >= settings.repository_import_max_retries:
            import_service.mark_import_failed(
                db,
                job_uuid,
                "Repository import failed after retries: transient error",
                clone_executor=clone_executor,
            )
            logger.warning(
                "Repository import failed after retries",
                extra={"import_id": import_id, "retries": retries},
            )
            return {"import_id": import_id, "status": "FAILED"}
        countdown = min(60, 5 * (2**retries))
        logger.info(
            "Retrying repository import after transient failure",
            extra={"import_id": import_id, "retries": retries, "countdown": countdown},
        )
        raise self.retry(exc=exc, countdown=countdown) from exc
    finally:
        db.close()

    status = job.status if job is not None else "missing"
    return {"import_id": import_id, "status": status}
