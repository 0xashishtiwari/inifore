"""Monitoring service: agent runs, approvals/snapshots, sources, queries.

The agent runs over a completed scan's consolidated integration
records (``repository_scan_service.build_summary``) and upserts one
``MonitoredAPI`` candidate per integration key.  User approval freezes
``approved_snapshot`` and seeds monitor sources; later scans refresh
candidate fields but never overwrite an approved snapshot.
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.monitoring_agent import MonitoringAgent
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.monitored_api import (
    ApiChangeEvent,
    ApprovalStatus,
    ChangeSeverity,
    ChangeStatus,
    MonitoredAPI,
    MonitoringStatus,
    MonitorSource,
    PullRequestRecord,
    PullRequestStatus,
)
from app.models.repository import Repository
from app.models.repository_scan import RepositoryScan
from app.services import repository_import_service as import_service
from app.services import repository_scan_service as scan_service

logger = get_logger(__name__)

_SOURCE_TYPES = {"openapi", "docs", "changelog", "endpoint", "custom"}


class MonitoringTargetNotFound(LookupError):
    """Repository/monitored-API/source/pr does not exist for this user (404)."""


def _now() -> datetime:
    return datetime.now(UTC)


def _load_repo(db: Session, *, user_id: UUID, repository_id: UUID) -> Repository:
    try:
        return import_service.load_owned_repository(
            db, user_id=user_id, repository_id=repository_id, require_accessible=False
        )
    except import_service.RepositoryImportTargetNotFound as exc:
        raise MonitoringTargetNotFound(str(exc)) from exc


# --- Agent runs ---------------------------------------------------------------


def _freeze_snapshot(row: MonitoredAPI, scan: RepositoryScan | None) -> dict:
    """Immutable snapshot of the integration exactly as approved."""
    return {
        "integration_key": row.integration_key,
        "service_name": row.service_name,
        "provider_id": row.provider_id,
        "hostname": row.hostname,
        "base_url": row.base_url,
        "category": row.category,
        "sdk_name": row.sdk_name,
        "http_client": row.http_client,
        "importance": row.importance,
        "features": list(row.features or []),
        "operations": list(row.operations or []),
        "source_files": list(row.source_files or []),
        "scan_id": str(scan.id) if scan is not None else None,
        "commit_sha": scan.commit_sha if scan is not None else None,
        "captured_at": _now().isoformat(),
    }


def run_agent_for_scan(
    db: Session,
    scan: RepositoryScan,
    *,
    settings: Settings | None = None,
    agent: MonitoringAgent | None = None,
) -> dict:
    """Run the monitoring agent over one completed scan; upsert candidates.

    Returns a small summary dict.  Never raises for agent/LLM failures —
    callers treat monitoring analysis as best-effort so a Gemini outage
    can never fail a repository scan.
    """
    settings = settings or get_settings()
    summary = scan_service.build_summary(db, scan)
    records = summary.get("integrations") or []
    agent = agent or MonitoringAgent(settings)
    analysis = agent.analyze(records)

    now = _now()
    created = updated = 0
    for candidate in analysis.candidates:
        row = db.scalar(
            select(MonitoredAPI).where(
                MonitoredAPI.repository_id == scan.repository_id,
                MonitoredAPI.integration_key == candidate.integration_key,
            )
        )
        if row is None:
            row = MonitoredAPI(
                user_id=scan.user_id,
                repository_id=scan.repository_id,
                scan_id=scan.id,
                integration_key=candidate.integration_key,
                approval_status=ApprovalStatus.PENDING_REVIEW,
                monitoring_status=MonitoringStatus.NOT_STARTED,
            )
            db.add(row)
            created += 1
        else:
            # Refresh candidate fields from the newest scan.  An approved
            # snapshot is frozen separately and is NOT touched here; a
            # rejected candidate that a new scan evidences again goes
            # back to pending review.
            if row.approval_status == ApprovalStatus.REJECTED:
                row.approval_status = ApprovalStatus.PENDING_REVIEW
                row.monitoring_status = MonitoringStatus.NOT_STARTED
                row.approved_snapshot = None
                row.approved_at = None
            row.scan_id = scan.id
            updated += 1

        row.service_name = candidate.service_name
        row.provider_id = candidate.provider_id
        row.hostname = candidate.hostname
        row.base_url = candidate.base_url
        row.category = candidate.category
        row.sdk_name = candidate.sdk_name
        row.http_client = candidate.http_client
        row.eligibility = candidate.eligibility
        row.agent_verdict = candidate.verdict
        row.agent_reasoning = candidate.reasoning
        row.agent_confidence = candidate.confidence
        row.agent_model = candidate.model
        row.importance = candidate.importance
        row.features = candidate.features
        row.operations = candidate.operations
        row.source_files = candidate.source_files
        row.evidence = candidate.evidence
        row.unresolved_items = candidate.unresolved_items
        row.last_agent_run_at = now
        db.flush()

        # Seed sources the agent proposed (idempotent by URL).  User-added
        # sources are never removed.
        existing_urls = {
            source.source_url
            for source in db.scalars(
                select(MonitorSource).where(
                    MonitorSource.monitored_api_id == row.id
                )
            )
        }
        for suggested in candidate.suggested_sources:
            url = suggested.get("source_url")
            if not url or url in existing_urls:
                continue
            db.add(
                MonitorSource(
                    monitored_api_id=row.id,
                    source_type=_normalize_source_type(suggested.get("source_type")),
                    source_url=url[:2048],
                    label=(suggested.get("label") or None),
                    origin=suggested.get("origin") or "agent",
                )
            )
            existing_urls.add(url)

    # Candidates the current rules no longer evidence (e.g. framework
    # packages previously proposed) are retired, not deleted: pending
    # rows become REJECTED/IGNORE so history stays visible in the DB
    # but they disappear from the approval queue.  Approved snapshots
    # are never touched.
    candidate_keys = {c.integration_key for c in analysis.candidates}
    stale = list(
        db.scalars(
            select(MonitoredAPI).where(
                MonitoredAPI.repository_id == scan.repository_id,
                MonitoredAPI.approval_status == ApprovalStatus.PENDING_REVIEW,
            )
        )
    )
    retired = 0
    for row in stale:
        if row.integration_key not in candidate_keys:
            row.approval_status = ApprovalStatus.REJECTED
            row.agent_verdict = "IGNORE"
            row.agent_reasoning = (
                "No longer evidenced after scanner reclassification "
                f"(was: {row.agent_reasoning or 'no reasoning'}). "
                "Retired automatically; history preserved."
            )[:1000]
            retired += 1

    db.commit()
    result = {
        "scan_id": str(scan.id),
        "repository_id": str(scan.repository_id),
        "candidates": len(analysis.candidates),
        "created": created,
        "updated": updated,
        "retired": retired,
        "excluded_count": analysis.excluded_count,
        "excluded_reasons": analysis.excluded_reasons,
        "model_used": analysis.model_used,
    }
    logger.info(
        "Monitoring agent analysis complete",
        extra={
            "scan_id": result["scan_id"],
            "repository_id": result["repository_id"],
            "candidates_created": created,
            "candidates_updated": updated,
            "excluded_count": analysis.excluded_count,
        },
    )
    return result


def _normalize_source_type(value: object) -> str:
    raw = str(value or "custom").strip().lower()
    return raw if raw in _SOURCE_TYPES else "custom"


def remap_monitored_api_keys(db: Session, *, commit: bool = True) -> dict:
    """Remap legacy ``sdk:<provider>`` keys to canonical ``provider:<id>``.

    The scanner now groups SDK + direct-HTTP evidence under
    ``provider:<registry_id>``.  Rows created under the old scheme are
    renamed in place; on collision the APPROVED row wins, sources are
    merged (by URL) into the keeper, and the pending duplicate is
    deleted only after its sources moved.  Approved snapshots and
    change/PR history keyed by the keeper row are preserved.
    """
    from app.models.monitored_api import MonitorSource as _Source

    rows = list(db.scalars(select(MonitoredAPI)))
    renamed = merged = 0
    for row in rows:
        if not row.provider_id:
            continue
        new_key = f"provider:{row.provider_id}"
        if row.integration_key == new_key:
            continue
        keeper = db.scalar(
            select(MonitoredAPI).where(
                MonitoredAPI.repository_id == row.repository_id,
                MonitoredAPI.integration_key == new_key,
                MonitoredAPI.id != row.id,
            )
        )
        if keeper is None:
            row.integration_key = new_key
            renamed += 1
            continue
        # Collision: prefer the approved row as keeper.
        if (
            keeper.approval_status != ApprovalStatus.APPROVED
            and row.approval_status == ApprovalStatus.APPROVED
        ):
            keeper, row = row, keeper
        existing_urls = {
            s.source_url
            for s in db.scalars(
                select(_Source).where(_Source.monitored_api_id == keeper.id)
            )
        }
        for source in list(row.sources or []):
            if source.source_url in existing_urls:
                db.delete(source)
            else:
                source.monitored_api_id = keeper.id
                existing_urls.add(source.source_url)
        db.delete(row)
        merged += 1
        db.flush()
    if commit:
        db.commit()
    return {"renamed": renamed, "merged": merged}


# --- Approvals ------------------------------------------------------------------


def approve_monitored_api(
    db: Session, row: MonitoredAPI, scan: RepositoryScan | None = None
) -> MonitoredAPI:
    """Approve a candidate: freeze its snapshot and start monitoring."""
    if row.approval_status != ApprovalStatus.APPROVED:
        row.approved_snapshot = _freeze_snapshot(row, scan)
        row.approved_at = _now()
    row.approval_status = ApprovalStatus.APPROVED
    row.monitoring_status = MonitoringStatus.ACTIVE
    db.commit()
    db.refresh(row)
    return row


def approve_many(
    db: Session, *, user_id: UUID, repository_id: UUID, ids: list[UUID]
) -> tuple[list[MonitoredAPI], int]:
    """Approve selected candidates; returns (approved rows, skipped count)."""
    _load_repo(db, user_id=user_id, repository_id=repository_id)
    approved: list[MonitoredAPI] = []
    skipped = 0
    seen: set[UUID] = set()
    for row_id in ids:
        if row_id in seen:
            continue
        seen.add(row_id)
        row = get_monitored_api(
            db, user_id=user_id, repository_id=repository_id, monitored_api_id=row_id
        )
        if row is None:
            skipped += 1
            continue
        scan = db.get(RepositoryScan, row.scan_id) if row.scan_id else None
        approve_monitored_api(db, row, scan)
        approved.append(row)
    return approved, skipped


def reject_monitored_api(db: Session, row: MonitoredAPI) -> MonitoredAPI:
    row.approval_status = ApprovalStatus.REJECTED
    row.monitoring_status = MonitoringStatus.NOT_STARTED
    db.commit()
    db.refresh(row)
    return row


def set_monitoring_paused(db: Session, row: MonitoredAPI, *, paused: bool) -> MonitoredAPI:
    if row.approval_status != ApprovalStatus.APPROVED:
        raise MonitoringTargetNotFound("API is not approved for monitoring")
    row.monitoring_status = (
        MonitoringStatus.PAUSED if paused else MonitoringStatus.ACTIVE
    )
    db.commit()
    db.refresh(row)
    return row


# --- Queries --------------------------------------------------------------------


def get_monitored_api(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID | None,
    monitored_api_id: UUID,
) -> MonitoredAPI | None:
    conditions = [
        MonitoredAPI.id == monitored_api_id,
        MonitoredAPI.user_id == user_id,
    ]
    if repository_id is not None:
        conditions.append(MonitoredAPI.repository_id == repository_id)
    return db.scalar(select(MonitoredAPI).where(*conditions))


def get_owned_monitored_api(
    db: Session, *, user_id: UUID, repository_id: UUID, monitored_api_id: UUID
) -> MonitoredAPI:
    _load_repo(db, user_id=user_id, repository_id=repository_id)
    row = get_monitored_api(
        db, user_id=user_id, repository_id=repository_id, monitored_api_id=monitored_api_id
    )
    if row is None:
        raise MonitoringTargetNotFound("Monitored API not found")
    return row


def list_monitored_apis(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID | None = None,
    approval_status: str | None = None,
    agent_verdict: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[MonitoredAPI], int]:
    conditions = [MonitoredAPI.user_id == user_id]
    if repository_id is not None:
        _load_repo(db, user_id=user_id, repository_id=repository_id)
        conditions.append(MonitoredAPI.repository_id == repository_id)
    if approval_status:
        conditions.append(
            MonitoredAPI.approval_status == approval_status.upper()
        )
    if agent_verdict:
        conditions.append(MonitoredAPI.agent_verdict == agent_verdict.upper())
    base = select(MonitoredAPI).where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(
        db.scalars(
            base.order_by(
                MonitoredAPI.approval_status.asc(),
                MonitoredAPI.service_name.asc(),
                MonitoredAPI.id.asc(),
            )
            .offset(offset)
            .limit(limit)
        )
    )
    return rows, int(total)


# --- Sources ----------------------------------------------------------------------


def list_sources(
    db: Session, *, user_id: UUID, repository_id: UUID, monitored_api_id: UUID
) -> list[MonitorSource]:
    row = get_owned_monitored_api(
        db, user_id=user_id, repository_id=repository_id, monitored_api_id=monitored_api_id
    )
    return list(
        db.scalars(
            select(MonitorSource)
            .where(MonitorSource.monitored_api_id == row.id)
            .order_by(MonitorSource.created_at.asc(), MonitorSource.id.asc())
        )
    )


def add_source(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID,
    monitored_api_id: UUID,
    source_type: str,
    source_url: str,
    label: str | None = None,
) -> MonitorSource:
    row = get_owned_monitored_api(
        db, user_id=user_id, repository_id=repository_id, monitored_api_id=monitored_api_id
    )
    url = source_url.strip()
    if not url.startswith(("http://", "https://")):
        raise ValueError("Source URL must be an absolute http(s) URL")
    existing = db.scalar(
        select(MonitorSource).where(
            MonitorSource.monitored_api_id == row.id,
            MonitorSource.source_url == url,
        )
    )
    if existing is not None:
        return existing
    source = MonitorSource(
        monitored_api_id=row.id,
        source_type=_normalize_source_type(source_type),
        source_url=url[:2048],
        label=label,
        origin="user",
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return source


def get_owned_source(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID,
    monitored_api_id: UUID,
    source_id: UUID,
) -> MonitorSource:
    row = get_owned_monitored_api(
        db, user_id=user_id, repository_id=repository_id, monitored_api_id=monitored_api_id
    )
    source = db.scalar(
        select(MonitorSource).where(
            MonitorSource.id == source_id,
            MonitorSource.monitored_api_id == row.id,
        )
    )
    if source is None:
        raise MonitoringTargetNotFound("Monitor source not found")
    return source


def update_source(db: Session, source: MonitorSource, **changes: object) -> MonitorSource:
    if "is_active" in changes and changes["is_active"] is not None:
        source.is_active = bool(changes["is_active"])
    if changes.get("source_type"):
        source.source_type = _normalize_source_type(changes["source_type"])
    if changes.get("source_url"):
        url = str(changes["source_url"]).strip()
        if not url.startswith(("http://", "https://")):
            raise ValueError("Source URL must be an absolute http(s) URL")
        source.source_url = url[:2048]
        source.content_hash = None
        source.last_contract = None
        source.last_status = None
    if changes.get("label") is not None:
        source.label = str(changes["label"]) or None
    db.commit()
    db.refresh(source)
    return source


def delete_source(db: Session, source: MonitorSource) -> None:
    db.delete(source)
    db.commit()


# --- Changes & pull requests -------------------------------------------------------


def list_change_events(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID | None = None,
    severity: str | None = None,
    status: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[ApiChangeEvent], int]:
    conditions = [ApiChangeEvent.user_id == user_id]
    if repository_id is not None:
        _load_repo(db, user_id=user_id, repository_id=repository_id)
        conditions.append(ApiChangeEvent.repository_id == repository_id)
    if severity:
        conditions.append(ApiChangeEvent.severity == severity.upper())
    if status:
        conditions.append(ApiChangeEvent.status == status.upper())
    base = select(ApiChangeEvent).where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(
        db.scalars(
            base.order_by(ApiChangeEvent.created_at.desc(), ApiChangeEvent.id.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    return rows, int(total)


def get_owned_change_event(
    db: Session, *, user_id: UUID, repository_id: UUID, change_id: UUID
) -> ApiChangeEvent:
    _load_repo(db, user_id=user_id, repository_id=repository_id)
    event = db.scalar(
        select(ApiChangeEvent).where(
            ApiChangeEvent.id == change_id,
            ApiChangeEvent.user_id == user_id,
            ApiChangeEvent.repository_id == repository_id,
        )
    )
    if event is None:
        raise MonitoringTargetNotFound("API change not found")
    return event


def list_pull_requests(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[PullRequestRecord], int]:
    conditions = [PullRequestRecord.user_id == user_id]
    if repository_id is not None:
        _load_repo(db, user_id=user_id, repository_id=repository_id)
        conditions.append(PullRequestRecord.repository_id == repository_id)
    base = select(PullRequestRecord).where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(
        db.scalars(
            base.order_by(PullRequestRecord.created_at.desc(), PullRequestRecord.id.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    return rows, int(total)


def monitoring_summary(db: Session, *, user_id: UUID) -> dict:
    settings = get_settings()

    def count(model, *conditions) -> int:
        return int(
            db.scalar(
                select(func.count()).where(model.user_id == user_id, *conditions)
            )
            or 0
        )

    return {
        "pending_review": count(
            MonitoredAPI, MonitoredAPI.approval_status == ApprovalStatus.PENDING_REVIEW
        ),
        "monitoring": count(
            MonitoredAPI, MonitoredAPI.monitoring_status == MonitoringStatus.ACTIVE
        ),
        "paused": count(
            MonitoredAPI, MonitoredAPI.monitoring_status == MonitoringStatus.PAUSED
        ),
        "rejected": count(
            MonitoredAPI, MonitoredAPI.approval_status == ApprovalStatus.REJECTED
        ),
        "new_changes": count(ApiChangeEvent, ApiChangeEvent.status == ChangeStatus.NEW),
        "breaking_changes": count(
            ApiChangeEvent,
            ApiChangeEvent.severity == ChangeSeverity.BREAKING,
            ApiChangeEvent.status == ChangeStatus.NEW,
        ),
        "pull_requests_created": count(
            PullRequestRecord, PullRequestRecord.status == PullRequestStatus.CREATED
        ),
        "pull_requests_failed": count(
            PullRequestRecord, PullRequestRecord.status == PullRequestStatus.FAILED
        ),
        "agent_llm_enabled": settings.gemini_api_key is not None
        and bool(settings.gemini_api_key.get_secret_value().strip()),
        "agent_model": settings.gemini_model,
    }
