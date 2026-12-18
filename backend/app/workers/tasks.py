"""Background tasks executed by Celery workers."""

import logging

from app.workers.celery_app import celery_app

logger = logging.getLogger(__name__)


@celery_app.task(name="app.workers.tasks.add_numbers")
def add_numbers(a: int, b: int) -> int:
    """Return the sum of two integers (test/background task)."""
    # job_id/type context comes from the logging contextvars (set by the
    # Celery signals in celery_app.py) — no sensitive data is logged.
    logger.info("Executing add_numbers task")
    return a + b


@celery_app.task(name="app.workers.tasks.worker_health_check")
def worker_health_check() -> dict[str, str]:
    """Return worker liveness information."""
    return {"status": "ok"}
