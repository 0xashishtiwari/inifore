"""Phase 1 contract discovery: probe candidates, validate, snapshot, baseline.

Deterministic and provider-agnostic.  Candidate URLs come only from:
user/system monitor sources attached to the API, well-known contract
paths under the integration's own established origin, and the curated
provider catalog — never invented hosts.  Every probe is recorded as a
``ContractDiscoveryAttempt``; every validated contract becomes an
immutable ``ContractSnapshot``.  The first valid snapshot for an API is
its baseline; invalid/incomplete responses never touch the baseline.
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.contract_normalize import ParsedContract, parse_contract
from app.agent.provider_sources import derive_sources, origin_of
from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.contract_snapshot import (
    ContractDiscoveryAttempt,
    ContractSnapshot,
)
from app.models.monitored_api import ApprovalStatus, MonitoredAPI, MonitorSource
from app.services.api_monitor_service import FetchResult, validate_public_url
from app.services.monitoring_service import MonitoringTargetNotFound

logger = get_logger(__name__)

Fetcher = Callable[[str, Settings], FetchResult]

_ORIGIN_PATHS: tuple[tuple[str, str], ...] = (
    ("/openapi.json", "openapi"),
    ("/swagger.json", "openapi"),
    ("/openapi.yaml", "openapi"),
    ("/swagger.yaml", "openapi"),
    ("/.well-known/openapi.json", "openapi"),
    ("/graphql", "graphql"),
)
_SOURCE_HINT_TYPES = {"openapi", "graphql", "jsonschema", "custom"}


@dataclass(frozen=True)
class ContractCandidate:
    url: str
    discovery_method: str  # monitor_source | derived_origin | provider_catalog | manual
    source_type_hint: str | None = None
    monitor_source_id: UUID | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def derive_candidates(
    db: Session, monitored_api: MonitoredAPI, *, limit: int
) -> list[ContractCandidate]:
    """Ordered, de-duplicated discovery candidates for one approved API."""
    candidates: list[ContractCandidate] = []
    seen: set[str] = set()

    def add(candidate: ContractCandidate) -> None:
        url = candidate.url.strip()
        if url and url not in seen:
            seen.add(url)
            candidates.append(candidate)

    # 1. Attached monitor sources (user-added first-class contracts).
    sources = list(
        db.scalars(
            select(MonitorSource)
            .where(
                MonitorSource.monitored_api_id == monitored_api.id,
                MonitorSource.is_active.is_(True),
            )
            .order_by(MonitorSource.created_at.asc(), MonitorSource.id.asc())
        )
    )
    for source in sources:
        if source.source_type in {"openapi", "custom", "endpoint"} or source.source_url.endswith(
            (".json", ".yaml", ".yml")
        ):
            add(
                ContractCandidate(
                    url=source.source_url,
                    discovery_method="monitor_source",
                    source_type_hint=source.source_type if source.source_type in _SOURCE_HINT_TYPES else None,
                    monitor_source_id=source.id,
                )
            )

    # 2. Well-known paths under the integration's established origin.
    snapshot = monitored_api.approved_snapshot or {}
    origin = origin_of(snapshot.get("base_url") or monitored_api.base_url)
    if origin:
        for path, hint in _ORIGIN_PATHS:
            add(
                ContractCandidate(
                    url=origin + path,
                    discovery_method="derived_origin",
                    source_type_hint=hint,
                )
            )

    # 3. Curated provider catalog OpenAPI entries (docs/changelog are
    #    monitoring sources for change detection, not contracts).
    for entry in derive_sources(
        provider_id=monitored_api.provider_id,
        base_url=monitored_api.base_url,
        service_name=monitored_api.service_name,
    ):
        if entry.get("source_type") == "openapi":
            add(
                ContractCandidate(
                    url=entry["source_url"],
                    discovery_method="provider_catalog",
                    source_type_hint="openapi",
                )
            )

    return candidates[:limit]


def _record_attempt(
    db: Session,
    *,
    monitored_api: MonitoredAPI,
    candidate: ContractCandidate,
    status: str,
    error_message: str | None = None,
    content_hash: str | None = None,
    parsed: ParsedContract | None = None,
    snapshot_id: UUID | None = None,
    http_status: int | None = None,
) -> ContractDiscoveryAttempt:
    attempt = ContractDiscoveryAttempt(
        monitored_api_id=monitored_api.id,
        monitor_source_id=candidate.monitor_source_id,
        repository_id=monitored_api.repository_id,
        user_id=monitored_api.user_id,
        candidate_url=candidate.url[:2048],
        discovery_method=candidate.discovery_method,
        status=status,
        error_message=error_message[:1000] if error_message else None,
        content_hash=content_hash,
        normalized_hash=parsed.normalized_hash if parsed else None,
        contract_type=parsed.contract_type if parsed else None,
        snapshot_id=snapshot_id,
        http_status=http_status,
        attempted_at=_now(),
    )
    db.add(attempt)
    return attempt


def _probe_candidate(
    db: Session,
    monitored_api: MonitoredAPI,
    candidate: ContractCandidate,
    *,
    settings: Settings,
    fetcher: Fetcher,
) -> ContractDiscoveryAttempt:
    """Fetch+validate one candidate; create a snapshot when valid/new."""
    rejection = validate_public_url(candidate.url)
    if rejection is not None:
        return _record_attempt(
            db,
            monitored_api=monitored_api,
            candidate=candidate,
            status="REJECTED_URL",
            error_message=rejection,
        )

    try:
        http_status, body = fetcher(candidate.url, settings)
    except ValueError as exc:
        return _record_attempt(
            db,
            monitored_api=monitored_api,
            candidate=candidate,
            status="REJECTED_URL",
            error_message=str(exc),
        )
    except Exception as exc:  # noqa: BLE001 - record and continue with other candidates
        return _record_attempt(
            db,
            monitored_api=monitored_api,
            candidate=candidate,
            status="UNREACHABLE",
            error_message=f"{type(exc).__name__}: {exc}"[:500],
        )

    if http_status != 200:
        return _record_attempt(
            db,
            monitored_api=monitored_api,
            candidate=candidate,
            status="UNREACHABLE",
            error_message=f"HTTP {http_status}",
            http_status=http_status,
        )

    content_hash = hashlib.sha256(body).hexdigest()
    parsed, reason = parse_contract(body)
    if parsed is None:
        return _record_attempt(
            db,
            monitored_api=monitored_api,
            candidate=candidate,
            status="INVALID_CONTRACT",
            error_message=reason or "invalid contract",
            content_hash=content_hash,
            http_status=http_status,
        )

    # Idempotency: identical normalized contract already snapshotted
    # for this API+source -> no duplicate snapshot.
    existing = db.scalar(
        select(ContractSnapshot).where(
            ContractSnapshot.monitored_api_id == monitored_api.id,
            ContractSnapshot.source_url == candidate.url[:2048],
            ContractSnapshot.normalized_hash == parsed.normalized_hash,
        )
    )
    if existing is not None:
        return _record_attempt(
            db,
            monitored_api=monitored_api,
            candidate=candidate,
            status="UNCHANGED",
            content_hash=content_hash,
            parsed=parsed,
            snapshot_id=existing.id,
            http_status=http_status,
        )

    is_baseline = (
        db.scalar(
            select(ContractSnapshot.id).where(
                ContractSnapshot.monitored_api_id == monitored_api.id,
                ContractSnapshot.is_baseline.is_(True),
            )
        )
        is None
    )
    truncated = len(parsed.normalized_json.encode("utf-8")) > settings.contract_max_snapshot_bytes
    snapshot = ContractSnapshot(
        monitored_api_id=monitored_api.id,
        monitor_source_id=candidate.monitor_source_id,
        repository_id=monitored_api.repository_id,
        user_id=monitored_api.user_id,
        source_url=candidate.url[:2048],
        contract_type=parsed.contract_type,
        discovery_method=candidate.discovery_method,
        content_hash=content_hash,
        normalized_hash=parsed.normalized_hash,
        contract_version=parsed.version,
        fingerprint=parsed.fingerprint,
        normalized_contract=None if truncated else parsed.normalized,
        normalized_truncated=truncated,
        is_baseline=is_baseline,
        fetched_at=_now(),
    )
    db.add(snapshot)
    db.flush()

    # Keep the linked monitor source's last-seen state current for the
    # (later-phase) checker; never overwrites existing snapshots.
    if candidate.monitor_source_id is not None:
        source = db.get(MonitorSource, candidate.monitor_source_id)
        if source is not None:
            source.content_hash = content_hash
            source.last_contract = parsed.fingerprint
            source.last_status = "OK"
            source.last_error = None
            source.last_checked_at = _now()

    return _record_attempt(
        db,
        monitored_api=monitored_api,
        candidate=candidate,
        status="SUCCESS",
        content_hash=content_hash,
        parsed=parsed,
        snapshot_id=snapshot.id,
        http_status=http_status,
    )


def discover_contracts(
    db: Session,
    monitored_api: MonitoredAPI,
    *,
    settings: Settings | None = None,
    fetcher: Fetcher | None = None,
    candidate_urls: list[str] | None = None,
) -> dict:
    """Probe all candidates (or explicit URLs) and store valid snapshots."""
    settings = settings or get_settings()
    if fetcher is None:
        from app.services.api_monitor_service import default_fetcher

        fetcher = default_fetcher

    if candidate_urls is not None:
        candidates = [
            ContractCandidate(url=url, discovery_method="manual")
            for url in candidate_urls
            if url.strip()
        ]
    else:
        candidates = derive_candidates(
            db, monitored_api, limit=settings.contract_max_candidates
        )

    summary = {
        "candidates": len(candidates),
        "valid": 0,
        "unchanged": 0,
        "invalid": 0,
        "unreachable": 0,
        "rejected": 0,
        "baseline_created": False,
        "baseline_snapshot_id": None,
    }
    for candidate in candidates:
        attempt = _probe_candidate(
            db, monitored_api, candidate, settings=settings, fetcher=fetcher
        )
        db.flush()
        if attempt.status == "SUCCESS":
            summary["valid"] += 1
            snapshot = db.get(ContractSnapshot, attempt.snapshot_id) if attempt.snapshot_id else None
            if snapshot is not None and snapshot.is_baseline:
                summary["baseline_created"] = True
                summary["baseline_snapshot_id"] = str(snapshot.id)
        elif attempt.status == "UNCHANGED":
            summary["unchanged"] += 1
        elif attempt.status == "INVALID_CONTRACT":
            summary["invalid"] += 1
        elif attempt.status == "REJECTED_URL":
            summary["rejected"] += 1
        else:
            summary["unreachable"] += 1
        db.commit()
    logger.info(
        "Contract discovery complete",
        extra={
            "monitored_api_id": str(monitored_api.id),
            "candidates": summary["candidates"],
            "valid": summary["valid"],
            "baseline_created": summary["baseline_created"],
        },
    )
    return summary


def list_snapshots(
    db: Session, monitored_api: MonitoredAPI, *, limit: int = 50, offset: int = 0
) -> tuple[list[ContractSnapshot], int]:
    from sqlalchemy import func

    base = select(ContractSnapshot).where(
        ContractSnapshot.monitored_api_id == monitored_api.id
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(
        db.scalars(
            base.order_by(ContractSnapshot.created_at.desc(), ContractSnapshot.id.desc())
            .offset(offset)
            .limit(limit)
        )
    )
    return rows, int(total)


def get_snapshot(
    db: Session, monitored_api: MonitoredAPI, snapshot_id: UUID
) -> ContractSnapshot | None:
    return db.scalar(
        select(ContractSnapshot).where(
            ContractSnapshot.id == snapshot_id,
            ContractSnapshot.monitored_api_id == monitored_api.id,
        )
    )


def list_attempts(
    db: Session, monitored_api: MonitoredAPI, *, limit: int = 50, offset: int = 0
) -> tuple[list[ContractDiscoveryAttempt], int]:
    from sqlalchemy import func

    base = select(ContractDiscoveryAttempt).where(
        ContractDiscoveryAttempt.monitored_api_id == monitored_api.id
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(
        db.scalars(
            base.order_by(
                ContractDiscoveryAttempt.created_at.desc(),
                ContractDiscoveryAttempt.id.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
    )
    return rows, int(total)


def require_approved(monitored_api: MonitoredAPI) -> None:
    if monitored_api.approval_status != ApprovalStatus.APPROVED:
        raise MonitoringTargetNotFound(
            "Contract discovery requires an approved monitored API"
        )
