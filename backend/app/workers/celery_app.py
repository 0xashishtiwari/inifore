"""Celery application configuration (separate from FastAPI).

Broker and result backend both default to Redis (see
``Settings.resolved_celery_*``). Run a worker with::

    uv run celery -A app.workers.celery_app worker --loglevel=info

On Windows add ``--pool=solo`` (the default prefork pool is unsupported).
"""

from contextvars import Token

from celery import Celery
from celery.signals import (
    celeryd_init,
    task_postrun,
    task_prerun,
    worker_process_init,
)

from app.core.config import get_settings
from app.core.logging import (
    configure_logging,
    reset_job_id,
    set_job_id,
)

settings = get_settings()

celery_app = Celery(
    "universal_api",
    broker=settings.resolved_celery_broker_url,
    backend=settings.resolved_celery_result_backend,
    include=[
        "app.workers.tasks",
        "app.workers.repository_import_tasks",
        "app.workers.repository_scan_tasks",
        "app.workers.monitoring_tasks",
    ],
)

# Periodic monitoring sweep: re-check every approved API's sources.
# Interval is settings-driven (MONITORING_INTERVAL_HOURS, default 24h);
# a non-positive value disables the schedule.
_beat_schedule: dict[str, dict[str, object]] = {}
if settings.monitoring_interval_hours and settings.monitoring_interval_hours > 0:
    _beat_schedule["check-monitored-apis"] = {
        "task": "app.workers.monitoring_tasks.check_all_monitored_apis",
        "schedule": float(settings.monitoring_interval_hours) * 3600.0,
    }

celery_app.conf.update(
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],
    task_track_started=settings.celery_task_track_started,
    timezone=settings.celery_timezone,
    enable_utc=True,
    result_expires=3600,
    # Use the shared structured logging instead of Celery's root hijack.
    worker_hijack_root_logger=False,
    beat_schedule=_beat_schedule,
)


def _configure_worker_logging(**kwargs: object) -> None:
    """Install the shared JSON logging in worker/child processes."""
    configure_logging(settings.log_level, settings.log_format)


celeryd_init.connect(_configure_worker_logging)
worker_process_init.connect(_configure_worker_logging)

_job_id_tokens: dict[str, Token[str | None]] = {}


@task_prerun.connect
def _bind_job_id(task_id: str | None = None, **kwargs: object) -> None:
    """Bind the Celery task id as job_id for logs emitted by the task."""
    if task_id:
        _job_id_tokens[task_id] = set_job_id(task_id)


@task_postrun.connect
def _unbind_job_id(task_id: str | None = None, **kwargs: object) -> None:
    """Remove the job_id binding after the task finishes."""
    if task_id:
        token = _job_id_tokens.pop(task_id, None)
        if token is not None:
            reset_job_id(token)
