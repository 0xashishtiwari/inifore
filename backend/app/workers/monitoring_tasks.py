"""Celery tasks for the monitoring agent and API checker.

- ``run_monitoring_analysis``: agent over a completed scan.
- ``check_monitored_api``: one approved API, on demand.
- ``check_all_monitored_apis``: periodic sweep (Celery beat).
- ``create_pull_request_for_change``: open a PR for a change event.

All tasks are best-effort: failures are logged and recorded on rows,
never propagated as wedged jobs.
"""

from uuid import UUID

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.logging import get_logger
from app.models.monitored_api import ApiChangeEvent, MonitoredAPI
from app.models.repository_scan import RepositoryScan, RepositoryScanStatus
from app.services import api_monitor_service, monitoring_service, pull_request_service
from app.workers.celery_app import celery_app

logger = get_logger(__name__)


@celery_app.task(
    name="app.workers.monitoring_tasks.run_monitoring_analysis", bind=True
)
def run_monitoring_analysis(self, scan_id: str) -> dict[str, str]:
    """Run the monitoring agent over one completed scan (idempotent)."""
    settings = get_settings()
    scan_uuid = UUID(scan_id)
    db = SessionLocal()
    try:
        scan = db.get(RepositoryScan, scan_uuid)
        if scan is None or scan.status != RepositoryScanStatus.COMPLETED:
            return {"scan_id": scan_id, "status": "skipped"}
        result = monitoring_service.run_agent_for_scan(db, scan, settings=settings)
        return {"scan_id": scan_id, "status": "completed", **{k: str(v) for k, v in result.items() if k not in ("scan_id",)}}
    except Exception:  # noqa: BLE001 - agent failures must not break scanning
        db.rollback()
        logger.warning("Monitoring analysis failed", extra={"scan_id": scan_id})
        return {"scan_id": scan_id, "status": "failed"}
    finally:
        db.close()


@celery_app.task(
    name="app.workers.monitoring_tasks.check_monitored_api", bind=True
)
def check_monitored_api_task(self, monitored_api_id: str) -> dict[str, str]:
    """Check all active sources of one monitored API now."""
    settings = get_settings()
    api_uuid = UUID(monitored_api_id)
    db = SessionLocal()
    try:
        row = db.get(MonitoredAPI, api_uuid)
        if row is None:
            return {"monitored_api_id": monitored_api_id, "status": "missing"}
        result = api_monitor_service.check_monitored_api(db, row, settings=settings)
        return {
            "monitored_api_id": monitored_api_id,
            "status": "completed",
            "events_created": str(result["events_created"]),
            "prs_created": str(result["prs_created"]),
        }
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.warning(
            "Monitored API check failed", extra={"monitored_api_id": monitored_api_id}
        )
        return {"monitored_api_id": monitored_api_id, "status": "failed"}
    finally:
        db.close()


@celery_app.task(name="app.workers.monitoring_tasks.check_all_monitored_apis")
def check_all_monitored_apis() -> dict[str, int]:
    """Periodic sweep over every approved, active monitored API."""
    settings = get_settings()
    db = SessionLocal()
    try:
        return api_monitor_service.check_all_monitored_apis(db, settings=settings)
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.warning("Monitoring sweep failed")
        return {"apis": 0, "sources": 0, "events_created": 0, "prs_created": 0}
    finally:
        db.close()


@celery_app.task(
    name="app.workers.monitoring_tasks.create_pull_request_for_change", bind=True
)
def create_pull_request_for_change(self, change_event_id: str) -> dict[str, str]:
    """Open the GitHub PR for one detected change."""
    settings = get_settings()
    event_uuid = UUID(change_event_id)
    db = SessionLocal()
    try:
        event = db.get(ApiChangeEvent, event_uuid)
        if event is None:
            return {"change_event_id": change_event_id, "status": "missing"}
        record = pull_request_service.create_pr_for_change(db, event, settings=settings)
        return {"change_event_id": change_event_id, "status": record.status}
    except Exception:  # noqa: BLE001
        db.rollback()
        logger.warning(
            "PR creation task failed", extra={"change_event_id": change_event_id}
        )
        return {"change_event_id": change_event_id, "status": "failed"}
    finally:
        db.close()


def queue_analysis(scan_id: UUID) -> None:
    """Queue an analysis run; raises when the broker is unreachable."""
    run_monitoring_analysis.delay(str(scan_id))
