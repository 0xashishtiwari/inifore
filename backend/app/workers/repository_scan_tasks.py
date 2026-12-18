"""Celery task for repository scans (see repository_scan_service).

Thin wrapper mirroring the import task: open a session, delegate
lifecycle handling to :func:`execute_repository_scan`, and retry
transient infrastructure failures with exponential backoff.
"""

from uuid import UUID

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.services import repository_scan_service as scan_service
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(
    name="app.workers.repository_scan_tasks.scan_repository",
    bind=True,
    max_retries=None,  # enforced manually from settings below
)
def scan_repository(self, scan_id: str) -> dict[str, str]:
    """Execute one repository scan job by id (idempotent)."""
    settings = get_settings()
    scan_uuid = UUID(scan_id)
    db = SessionLocal()
    try:
        job = scan_service.execute_repository_scan(db, scan_uuid, settings=settings)
    except scan_service.TransientScanError as exc:
        retries = self.request.retries
        if retries >= settings.repository_scan_max_retries:
            scan_service.mark_scan_failed(
                db, scan_uuid, "Repository scan failed after retries: transient error"
            )
            logger.warning(
                "Repository scan failed after retries",
                extra={"scan_id": scan_id, "retries": retries},
            )
            return {"scan_id": scan_id, "status": "FAILED"}
        countdown = min(60, 5 * (2**retries))
        logger.info(
            "Retrying repository scan after transient failure",
            extra={"scan_id": scan_id, "retries": retries, "countdown": countdown},
        )
        raise self.retry(exc=exc, countdown=countdown) from exc
    except Exception:  # noqa: BLE001 - last-resort guard against wedged jobs
        # execute_repository_scan handles expected failures itself; if
        # anything still escapes (e.g. a DB error during completion),
        # fail the job explicitly instead of leaving it in PROCESSING.
        logger.warning(
            "Unexpected scan task failure",
            extra={"scan_id": scan_id},
        )
        try:
            db.rollback()
        except Exception:  # noqa: BLE001, S110 - best effort
            pass
        scan_service.mark_scan_failed(
            db, scan_uuid, "Repository scan failed unexpectedly"
        )
        return {"scan_id": scan_id, "status": "FAILED"}
    finally:
        db.close()

    status = job.status if job is not None else "missing"
    if job is not None and status == "COMPLETED":
        # Hand the scanner's consolidated integrations to the monitoring
        # agent so third-party API candidates are ready for approval in
        # the dashboard.  Best-effort: agent/LLM failures never fail the
        # scan (the scan row is already COMPLETED with its findings).
        try:
            from app.services import monitoring_service

            monitoring_service.run_agent_for_scan(db, job, settings=settings)
        except Exception:  # noqa: BLE001
            try:
                db.rollback()
            except Exception:  # noqa: BLE001, S110 - best effort
                pass
            logger.warning(
                "Monitoring agent analysis failed after scan",
                extra={"scan_id": scan_id},
            )
    return {"scan_id": scan_id, "status": status}
