"""Repository scan jobs: creation, execution, queries.

Mirrors the repository-import lifecycle: request-time creation
validates ownership + imported workspace and persists a ``PENDING``
job; worker-time execution claims the job, runs the static scanner
over the imported workspace, persists normalized findings, and
records ``COMPLETED``/``FAILED`` with sanitized errors.  Repository
code is never executed by any part of this flow.
"""

from __future__ import annotations

import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.logging import get_logger
from app.models.api_integration import APIIntegration
from app.models.repository import Repository
from app.models.repository_import import RepositoryImport, RepositoryImportStatus
from app.models.repository_scan import (
    RepositoryScan,
    RepositoryScanStatus,
    ScanFinding,
)
from app.scanner.classification import classify_finding
from app.scanner.file_traversal import (
    DEFAULT_EXCLUDED_DIRS,
    ScanLimitExceeded,
    ScannerConfig,
)
from app.scanner.integration_intelligence import (
    build_integration_records,
    enrich_integration_findings,
    integration_summary_counts,
)
from app.scanner.language_detector import normalize_language
from app.scanner.models import (
    ApiClassification,
    DetectionMethod,
    ImportanceLevel,
    IntegrationCategory,
    IntegrationType,
    NormalizedFinding,
    ResolutionStatus,
)
from app.scanner.orchestrator import RepositoryScanner
from app.scanner.redaction import redact_text
from app.scanner.url_resolution import url_origin
from app.services import repository_import_service as import_service
from app.services.repository_clone_service import (
    GitCloneExecutor,
    InvalidWorkspaceIdError,
)

logger = get_logger(__name__)

_LEGACY_TYPE_MAP = {
    "direct_http": "rest",
    "sdk": "sdk",
    "configuration": "configuration",
    "dependency": "dependency",
}


class RepositoryScanTargetNotFound(LookupError):
    """Repository/scan does not exist for this user (404)."""


class RepositoryScanImportNotFound(LookupError):
    """No successful import exists for this repository (404)."""


class RepositoryScanImportNotReady(ValueError):
    """The requested import is not a completed import (400)."""


class TransientScanError(RuntimeError):
    """Retryable execution failure; the job has been reset to PENDING."""


def scanner_config_from_settings(settings: Settings) -> ScannerConfig:
    extra = frozenset(
        part.strip()
        for part in (settings.repository_scan_excluded_dirs or "").split(",")
        if part.strip()
    )
    from app.scanner.classification import normalize_domain

    first_party = frozenset(
        host
        for part in (settings.first_party_domains or "").split(",")
        if part.strip() and (host := normalize_domain(part))
    )
    return ScannerConfig(
        excluded_dirs=DEFAULT_EXCLUDED_DIRS,
        extra_excluded_dirs=extra,
        max_file_size_bytes=settings.repository_scan_max_file_size_bytes,
        max_files=settings.repository_scan_max_files,
        max_total_size_bytes=settings.repository_scan_max_total_size_bytes,
        timeout_seconds=settings.repository_scan_timeout_seconds,
        first_party_domains=first_party,
    )


# --- Creation ---------------------------------------------------------------


def _is_stale_processing(scan: RepositoryScan, settings: Settings) -> bool:
    """True when an ACTIVE scan has outlived its time budget.

    A worker killed mid-scan (or crashed while persisting) otherwise
    wedges the row in PROCESSING forever — and blocks re-scans for
    the same import via the active-scan dedup check.  A PENDING scan
    whose task was discarded by a worker that predates the scan task
    (``never registered``) wedges the same way, so PENDING rows older
    than the budget (measured from creation) are stale too.
    """
    if scan.status not in RepositoryScanStatus.ACTIVE:
        return False
    reference = scan.started_at or scan.created_at
    if reference is None:
        return True
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    budget = timedelta(seconds=settings.repository_scan_timeout_seconds + 60)
    return datetime.now(UTC) - reference >= budget


def _active_scan_query(repository_id: UUID, import_id: UUID):
    return select(RepositoryScan).where(
        RepositoryScan.repository_id == repository_id,
        RepositoryScan.repository_import_id == import_id,
        RepositoryScan.status.in_(RepositoryScanStatus.ACTIVE),
    )


def create_repository_scan(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID,
    import_id: UUID | None = None,
    settings: Settings | None = None,
) -> tuple[RepositoryScan, bool, RepositoryImport]:
    """Validate access + imported workspace; persist a PENDING scan.

    Returns ``(scan, created, import_job)``.  ``created`` is False when
    an active scan for the same repository+import already exists.
    """
    settings = settings or get_settings()
    _ = settings
    repository = import_service.load_owned_repository(
        db, user_id=user_id, repository_id=repository_id, require_accessible=True
    )

    if import_id is not None:
        job = import_service.get_repository_import(
            db, user_id=user_id, repository_id=repository_id, import_id=import_id
        )
        if job.status != RepositoryImportStatus.COMPLETED or not job.workspace_id:
            raise RepositoryScanImportNotReady(
                "Repository import is not completed; import the repository before scanning"
            )
    else:
        try:
            job = import_service.get_latest_successful_import(
                db, user_id=user_id, repository_id=repository_id
            )
        except import_service.RepositoryImportTargetNotFound as exc:
            raise RepositoryScanImportNotFound(
                "No successful import found for this repository"
            ) from exc
        if not job.workspace_id:
            raise RepositoryScanImportNotFound(
                "No successful import found for this repository"
            )

    existing = db.scalar(_active_scan_query(repository.id, job.id))
    if existing is not None and _is_stale_processing(existing, settings):
        # Wedged by a dead worker: fail it so a fresh scan can start
        # instead of returning the stuck job forever.
        logger.warning(
            "Failing stale PROCESSING scan on new scan request",
            extra={"scan_id": str(existing.id)},
        )
        _fail_scan(
            db,
            existing,
            "Repository scan timed out or the worker stopped",
        )
        existing = None
    if existing is not None:
        return existing, False, job

    scan = RepositoryScan(
        repository_id=repository.id,
        user_id=user_id,
        repository_import_id=job.id,
        status=RepositoryScanStatus.PENDING,
        progress=0,
        workspace_id=job.workspace_id,
        commit_sha=job.commit_sha,
    )
    db.add(scan)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        winner = db.scalar(_active_scan_query(repository.id, job.id))
        if winner is not None:
            return winner, False, job
        raise
    db.refresh(scan)
    return scan, True, job


# --- Queries -----------------------------------------------------------------


def get_repository_scan(
    db: Session, *, user_id: UUID, repository_id: UUID, scan_id: UUID
) -> RepositoryScan:
    """Load one scan owned by the user for a repository (404 otherwise)."""
    import_service.load_owned_repository(
        db, user_id=user_id, repository_id=repository_id, require_accessible=False
    )
    scan = db.scalar(
        select(RepositoryScan).where(
            RepositoryScan.id == scan_id,
            RepositoryScan.repository_id == repository_id,
            RepositoryScan.user_id == user_id,
        )
    )
    if scan is None:
        raise RepositoryScanTargetNotFound("Scan not found")
    return scan


def get_scan_for_user(db: Session, *, user_id: UUID, scan_id: UUID) -> RepositoryScan:
    """Load one scan by id when it belongs to the user's repository."""
    scan = db.scalar(
        select(RepositoryScan)
        .join(Repository, Repository.id == RepositoryScan.repository_id)
        .where(
            RepositoryScan.id == scan_id,
            RepositoryScan.user_id == user_id,
            Repository.user_id == user_id,
        )
    )
    if scan is None:
        raise RepositoryScanTargetNotFound("Scan not found")
    return scan


def get_latest_scan(
    db: Session, *, user_id: UUID, repository_id: UUID
) -> RepositoryScan:
    """Load the most recent scan for a repository (404 if none)."""
    import_service.load_owned_repository(
        db, user_id=user_id, repository_id=repository_id, require_accessible=False
    )
    scan = db.scalar(
        select(RepositoryScan)
        .where(
            RepositoryScan.repository_id == repository_id,
            RepositoryScan.user_id == user_id,
        )
        .order_by(
            RepositoryScan.created_at.desc(),
            RepositoryScan.updated_at.desc(),
            RepositoryScan.id.desc(),
        )
        .limit(1)
    )
    if scan is None:
        raise RepositoryScanTargetNotFound("No scan found for this repository")
    return scan


def list_repository_scans(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[RepositoryScan], int]:
    """Paginated scan history for a repository (newest first)."""
    import_service.load_owned_repository(
        db, user_id=user_id, repository_id=repository_id, require_accessible=False
    )
    base = select(RepositoryScan).where(
        RepositoryScan.repository_id == repository_id,
        RepositoryScan.user_id == user_id,
    )
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(
        db.scalars(
            base.order_by(
                RepositoryScan.created_at.desc(),
                RepositoryScan.updated_at.desc(),
                RepositoryScan.id.desc(),
            )
            .offset(offset)
            .limit(limit)
        )
    )
    return rows, int(total)


def list_scan_findings(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID,
    scan_id: UUID,
    language: str | None = None,
    provider_name: str | None = None,
    integration_type: str | None = None,
    resolution_status: str | None = None,
    detection_method: str | None = None,
    http_method: str | None = None,
    classification: str | None = None,
    hostname: str | None = None,
    min_confidence: float | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[list[ScanFinding], int, RepositoryScan]:
    """Paginated, filtered findings for one scan (ownership enforced).

    By default only confirmed third-party endpoints are returned;
    pass ``classification="all"`` for every finding, or a specific
    classification (``INTERNAL_API``, ``LOCAL_OR_DEVELOPMENT``,
    ``CONFIGURATION_OR_DOCUMENTATION``, ``UNKNOWN_EXTERNAL``) for
    diagnostics.
    """
    scan = get_repository_scan(
        db, user_id=user_id, repository_id=repository_id, scan_id=scan_id
    )
    conditions = [ScanFinding.scan_id == scan.id]
    if language:
        conditions.append(
            func.lower(ScanFinding.language) == normalize_language(language)
        )
    if provider_name:
        lowered = provider_name.lower()
        conditions.append(func.lower(ScanFinding.provider_name) == lowered)
    if integration_type:
        conditions.append(
            func.lower(ScanFinding.integration_type) == integration_type.lower()
        )
    if resolution_status:
        conditions.append(
            func.lower(ScanFinding.resolution_status) == resolution_status.lower()
        )
    if detection_method:
        conditions.append(
            func.lower(ScanFinding.detection_method) == detection_method.lower()
        )
    if http_method:
        conditions.append(func.upper(ScanFinding.http_method) == http_method.upper())
    effective_classification = (classification or "THIRD_PARTY_API").upper()
    if effective_classification != "ALL":
        conditions.append(
            func.upper(ScanFinding.api_classification) == effective_classification
        )
    if hostname:
        conditions.append(
            func.lower(ScanFinding.hostname).contains(hostname.strip().lower())
        )
    if min_confidence is not None:
        conditions.append(ScanFinding.confidence >= min_confidence)
    base = select(ScanFinding).where(*conditions)
    total = db.scalar(select(func.count()).select_from(base.subquery())) or 0
    rows = list(
        db.scalars(
            base.order_by(
                ScanFinding.source_file.asc(),
                ScanFinding.line_number.asc(),
                ScanFinding.id.asc(),
            )
            .offset(offset)
            .limit(limit)
        )
    )
    return rows, int(total), scan


def get_scan_finding(
    db: Session,
    *,
    user_id: UUID,
    repository_id: UUID,
    scan_id: UUID,
    finding_id: UUID,
) -> ScanFinding:
    """Load one finding of one scan (404 otherwise)."""
    scan = get_repository_scan(
        db, user_id=user_id, repository_id=repository_id, scan_id=scan_id
    )
    finding = db.scalar(
        select(ScanFinding).where(
            ScanFinding.id == finding_id, ScanFinding.scan_id == scan.id
        )
    )
    if finding is None:
        raise RepositoryScanTargetNotFound("Finding not found")
    return finding


def get_finding_for_user(
    db: Session, *, user_id: UUID, finding_id: UUID
) -> ScanFinding:
    """Load one finding by id when its scan belongs to the user."""
    finding = db.scalar(
        select(ScanFinding)
        .join(RepositoryScan, RepositoryScan.id == ScanFinding.scan_id)
        .join(Repository, Repository.id == ScanFinding.repository_id)
        .where(
            ScanFinding.id == finding_id,
            RepositoryScan.user_id == user_id,
            Repository.user_id == user_id,
        )
    )
    if finding is None:
        raise RepositoryScanTargetNotFound("Finding not found")
    return finding


def get_scan_summary(
    db: Session, *, user_id: UUID, repository_id: UUID, scan_id: UUID
) -> dict:
    """Aggregate summary for one scan (counts derived from findings)."""
    scan = get_repository_scan(
        db, user_id=user_id, repository_id=repository_id, scan_id=scan_id
    )
    return build_summary(db, scan)


def _finding_from_row(row: ScanFinding) -> NormalizedFinding:
    """Reconstruct a NormalizedFinding from a persisted row, reclassified.

    The stored ``api_classification`` is the starting point, then the
    current classifier + enrichment re-derive category/key/features —
    so summaries reflect the *current* rules even for scans persisted
    before a classification fix (see ``reclassify_*`` to also update
    the stored columns).
    """
    stored_classification = ApiClassification(
        row.api_classification or ApiClassification.UNKNOWN_EXTERNAL.value
    )
    finding = NormalizedFinding(
        finding_id=str(row.id),
        repository_id=str(row.repository_id),
        scan_id=str(row.scan_id),
        integration_type=IntegrationType(row.integration_type),
        provider_name=row.provider_name,
        language=row.language,
        framework=row.framework,
        url=row.url,
        url_template=row.url_template,
        original_expression=row.original_expression,
        http_method=row.http_method,
        http_client_library=row.http_client_library,
        sdk_name=row.sdk_name,
        sdk_package=row.sdk_package,
        dependency_version=row.dependency_version,
        source_file=row.source_file,
        line_number=row.line_number,
        end_line_number=row.end_line_number,
        function_name=row.function_name,
        class_name=row.class_name,
        detection_method=DetectionMethod(row.detection_method),
        resolution_status=ResolutionStatus(row.resolution_status),
        api_classification=stored_classification,
        integration_category=None,
        integration_key=None,
        usage_level=row.usage_level,
        application_features=row.application_features or [],
        importance=ImportanceLevel(row.importance or "UNKNOWN"),
        hostname=row.hostname,
        endpoint_path=row.endpoint_path,
        base_url=row.base_url,
        classification_reason=row.classification_reason,
        confidence=row.confidence if row.confidence is not None else 0.5,
        evidence=row.evidence or {},
    )
    if stored_classification not in {
        ApiClassification.INTERNAL_API,
        ApiClassification.LOCAL_OR_DEVELOPMENT,
    }:
        finding = classify_finding(finding)
    return finding


def build_summary(db: Session, scan: RepositoryScan) -> dict:
    """Build the summary mapping for an already-authorized scan row."""
    languages: dict[str, int] = dict(scan.languages or {})
    rows = db.scalars(
        select(ScanFinding)
        .where(ScanFinding.scan_id == scan.id)
        .order_by(ScanFinding.source_file, ScanFinding.line_number)
    ).all()
    findings: list[NormalizedFinding] = [_finding_from_row(row) for row in rows]
    findings = enrich_integration_findings(findings)
    integrations = build_integration_records(findings)
    intelligence = integration_summary_counts(findings, integrations)
    category_counts: dict[str, int] = intelligence["integration_category_counts"]
    classification_counts = dict(Counter(f.api_classification.value for f in findings))
    api_findings = [
        finding
        for finding in findings
        if finding.integration_category
        and finding.integration_category.value == "API_INTEGRATION"
    ]
    host_counts = Counter(
        finding.hostname for finding in api_findings if finding.hostname
    )
    hostnames = [
        {"hostname": host, "count": count}
        for host, count in host_counts.most_common(20)
    ]
    sdk_packages = {
        finding.sdk_package or finding.sdk_name
        for finding in findings
        if finding.integration_type == IntegrationType.DEPENDENCY
        and (finding.sdk_package or finding.sdk_name)
    }
    sdks_detected = sorted(
        {
            record.service_name
            for record in integrations
            if record.category.value == "API_INTEGRATION" and record.sdk_name
        }
    )
    duration = scan.duration_seconds
    if duration is None and scan.started_at and scan.completed_at:
        duration = (scan.completed_at - scan.started_at).total_seconds()
    supported = [
        lang
        for lang in languages
        if lang
        in {
            "python",
            "javascript",
            "typescript",
            "java",
            "go",
            "php",
            "csharp",
            "ruby",
        }
    ]
    return {
        "scan_id": scan.id,
        "repository_id": scan.repository_id,
        "status": scan.status,
        "progress": scan.progress,
        "languages": languages,
        "detected_languages": sorted(languages),
        "supported_languages": sorted(supported),
        "unsupported_languages": sorted(set(languages) - set(supported)),
        "files_scanned": scan.files_scanned or 0,
        "files_skipped": scan.files_skipped or 0,
        "files_failed": scan.files_failed or 0,
        "api_integrations": int(intelligence["confirmed_api_integrations"]),
        "http_requests": sum(
            finding.integration_type == IntegrationType.DIRECT_HTTP
            for finding in api_findings
        ),
        "sdk_dependencies": len(sdk_packages),
        "sdk_findings": sum(
            finding.integration_type == IntegrationType.SDK for finding in findings
        ),
        "sdk_integrations_used": int(intelligence["sdk_integrations_used"]),
        "direct_http_integrations": int(intelligence["direct_http_integrations"]),
        "external_asset_providers": int(intelligence["external_asset_providers"]),
        "external_links": int(intelligence["external_links"]),
        "unknown_external_findings": int(intelligence["unknown_external_findings"]),
        "unused_sdk_dependencies": int(intelligence["unused_sdk_dependencies"]),
        "critical_high_integrations": int(intelligence["critical_high_integrations"]),
        "unique_confirmed_api_integrations": int(
            intelligence["unique_confirmed_api_integrations"]
        ),
        "active_sdk_integrations": int(intelligence["active_sdk_integrations"]),
        "sdk_dependency_only_integrations": int(
            intelligence["sdk_dependency_only_integrations"]
        ),
        "unique_api_operations": int(intelligence["unique_api_operations"]),
        "monitorable_integrations": int(intelligence["monitorable_integrations"]),
        "raw_evidence_records": int(intelligence["raw_evidence_records"]),
        "excluded_findings": int(intelligence["excluded_findings"]),
        "unresolved_host_findings": int(intelligence["unresolved_host_findings"]),
        "framework_utility_dependencies": int(
            intelligence["framework_utility_dependencies"]
        ),
        "classification_counts": classification_counts,
        "integration_category_counts": category_counts,
        "third_party_findings": len(api_findings),
        "hostnames": hostnames,
        "integrations": [record.model_dump(mode="json") for record in integrations],
        "dependency_findings": sum(
            finding.integration_type == IntegrationType.DEPENDENCY
            for finding in findings
        ),
        "total_findings": scan.total_findings or 0,
        "unresolved_findings": int(intelligence["unknown_external_findings"]),
        "sdks_detected": sdks_detected,
        "duration_seconds": duration,
        "error_message": scan.error_message,
        "started_at": scan.started_at,
        "completed_at": scan.completed_at,
        "created_at": scan.created_at,
        "updated_at": scan.updated_at,
    }


# --- Reclassification of persisted scans -----------------------------------
#
# Summaries already re-derive categories on read, but the findings API
# exposes stored columns.  Reclassification rewrites those columns with
# the current rules for every persisted finding — raw evidence, dedup
# keys, source locations, and scan history are preserved; only derived
# classification fields (and the scan's rollup counters) change.


def reclassify_findings_for_scan(
    db: Session, scan: RepositoryScan, *, commit: bool = True
) -> dict:
    """Re-derive stored classification fields for one scan's findings."""
    rows = list(
        db.scalars(
            select(ScanFinding)
            .where(ScanFinding.scan_id == scan.id)
            .order_by(ScanFinding.source_file, ScanFinding.line_number, ScanFinding.id)
        )
    )
    findings = enrich_integration_findings([_finding_from_row(r) for r in rows])
    transitions: Counter[str] = Counter()
    changed = 0
    for row, finding in zip(rows, findings, strict=True):
        new_values = {
            "api_classification": finding.api_classification.value,
            "integration_category": (
                finding.integration_category.value if finding.integration_category else None
            ),
            "integration_key": finding.integration_key,
            "usage_level": finding.usage_level,
            "application_features": finding.application_features or [],
            "importance": finding.importance.value,
            "hostname": finding.hostname,
            "endpoint_path": finding.endpoint_path,
            "base_url": finding.base_url,
            "classification_reason": finding.classification_reason,
        }
        old_category = row.integration_category or "(none)"
        new_category = new_values["integration_category"] or "(none)"
        dirty = any(getattr(row, field) != value for field, value in new_values.items())
        if dirty:
            changed += 1
            transitions[f"{old_category}->{new_category}"] += 1
            for field, value in new_values.items():
                setattr(row, field, value)
    records = build_integration_records(findings)
    counts = integration_summary_counts(findings, records)
    scan.api_integrations = int(counts["confirmed_api_integrations"])
    scan.http_requests = sum(
        1
        for f in findings
        if f.integration_category == IntegrationCategory.API_INTEGRATION
        and f.integration_type == IntegrationType.DIRECT_HTTP
    )
    scan.unresolved_findings = int(counts["unknown_external_findings"])
    if commit:
        db.commit()
    return {
        "scan_id": str(scan.id),
        "findings": len(rows),
        "changed": changed,
        "transitions": dict(transitions),
        "confirmed_api_integrations": int(counts["confirmed_api_integrations"]),
    }


def reclassify_all_findings(db: Session, *, dry_run: bool = False) -> dict:
    """Reclassify every persisted scan (optionally without committing)."""
    scan_ids = list(db.scalars(select(RepositoryScan.id)))
    results = []
    for scan_id in scan_ids:
        scan = db.get(RepositoryScan, scan_id)
        if scan is None:
            continue
        results.append(reclassify_findings_for_scan(db, scan, commit=not dry_run))
        if dry_run:
            db.rollback()
    return {
        "scans": len(results),
        "findings": sum(r["findings"] for r in results),
        "changed": sum(r["changed"] for r in results),
        "results": results,
    }


def _default_scanner_factory(settings: Settings):
    """Build the production scanner, wiring the optional AI classifier.

    AI classification is enabled only when explicitly configured
    (``SCANNER_AI_CLASSIFICATION_ENABLED``) and a Gemini key is present;
    otherwise the scan is fully deterministic.
    """

    def _factory() -> RepositoryScanner:
        ai_classifier = None
        key = settings.gemini_api_key
        if (
            settings.scanner_ai_classification_enabled
            and key is not None
            and key.get_secret_value().strip()
        ):
            from app.agent.finding_classifier import FindingClassifier
            from app.agent.gemini_client import GeminiClient

            ai_classifier = FindingClassifier(GeminiClient(settings))
        return RepositoryScanner(
            config=scanner_config_from_settings(settings),
            ai_classifier=ai_classifier,
        )

    return _factory


# --- Execution -----------------------------------------------------------------


def _fail_scan(db: Session, scan: RepositoryScan, message: str) -> RepositoryScan:
    scan.status = RepositoryScanStatus.FAILED
    scan.error_message = (
        redact_text(message, max_length=500) or "Repository scan failed"
    )
    scan.completed_at = datetime.now(UTC)
    db.commit()
    db.refresh(scan)
    return scan


def _reset_to_pending(db: Session, scan: RepositoryScan) -> None:
    scan.status = RepositoryScanStatus.PENDING
    scan.started_at = None
    scan.progress = 0
    db.commit()


def mark_scan_failed(db: Session, scan_id: UUID, message: str) -> RepositoryScan | None:
    """Fail a scan by id (queue failure / exhausted retries)."""
    scan = db.get(RepositoryScan, scan_id)
    if scan is None or scan.status in (
        RepositoryScanStatus.COMPLETED,
        RepositoryScanStatus.FAILED,
    ):
        return scan
    return _fail_scan(db, scan, message[:500])


def _dedup_key(finding) -> str:
    return "|".join(str(part) for part in finding.dedup_key())[:1024]


_HTTP_METHOD_RE = re.compile(r"[A-Z]{2,10}")


def _trunc(value: str | None, limit: int) -> str | None:
    """Truncate to a column length (Postgres enforces VARCHAR limits)."""
    if value is None:
        return None
    return value[:limit]


def _sanitize_http_method(value: str | None) -> str | None:
    """Keep only verb-shaped methods; anything else becomes unknown.

    Scanner adapters should already guarantee this, but a garbage
    expression-as-method (e.g. a ternary) must never reach the
    VARCHAR(20) column — that previously wedged scans in PROCESSING.
    """
    if not value:
        return None
    cleaned = value.strip().strip("\"'").upper()
    return cleaned if _HTTP_METHOD_RE.fullmatch(cleaned) else None


def _persist_findings(db: Session, scan: RepositoryScan, report) -> None:
    for f in report.findings:
        db.add(
            ScanFinding(
                scan_id=scan.id,
                repository_id=scan.repository_id,
                integration_type=_trunc(f.integration_type.value, 30),
                provider_name=_trunc(f.provider_name, 255),
                language=_trunc(f.language, 50),
                framework=_trunc(f.framework, 100),
                url=_trunc(f.url, 2048),
                url_template=_trunc(f.url_template, 2048),
                original_expression=f.original_expression,
                http_method=_sanitize_http_method(f.http_method),
                http_client_library=_trunc(f.http_client_library, 100),
                sdk_name=_trunc(f.sdk_name, 255),
                sdk_package=_trunc(f.sdk_package, 255),
                dependency_version=_trunc(f.dependency_version, 100),
                source_file=_trunc(f.source_file, 1024) or "",
                line_number=f.line_number,
                end_line_number=f.end_line_number,
                function_name=_trunc(f.function_name, 255),
                class_name=_trunc(f.class_name, 255),
                detection_method=_trunc(f.detection_method.value, 50),
                resolution_status=_trunc(f.resolution_status.value, 30),
                api_classification=_trunc(
                    getattr(f, "api_classification", None)
                    and f.api_classification.value,
                    32,
                )
                or "UNKNOWN_EXTERNAL",
                integration_category=_trunc(
                    getattr(f, "integration_category", None)
                    and f.integration_category.value,
                    40,
                ),
                integration_key=_trunc(getattr(f, "integration_key", None), 512),
                usage_level=_trunc(getattr(f, "usage_level", None), 30),
                application_features=f.application_features or [],
                importance=f.importance.value,
                hostname=_trunc(getattr(f, "hostname", None), 255),
                endpoint_path=_trunc(getattr(f, "endpoint_path", None), 1024),
                base_url=_trunc(getattr(f, "base_url", None), 2048),
                classification_reason=getattr(f, "classification_reason", None),
                confidence=f.confidence,
                evidence=f.evidence or {},
                dedup_key=_dedup_key(f),
            )
        )
    db.flush()
    # Roll up provider-level records into the legacy integrations table.
    # Only confirmed API integrations qualify — framework/utility,
    # asset, link, and configuration findings must never create
    # legacy "API integration" rows.
    seen: set[tuple[str, str]] = set()
    for f in report.findings:
        if not f.provider_name:
            continue
        if getattr(f, "integration_category", None) != IntegrationCategory.API_INTEGRATION:
            continue
        legacy_type = _LEGACY_TYPE_MAP.get(
            f.integration_type.value, f.integration_type.value
        )
        key = (f.provider_name[:100], legacy_type)
        if key in seen:
            continue
        seen.add(key)
        base_url = url_origin(f.url) if f.url else None
        existing = db.scalar(
            select(APIIntegration).where(
                APIIntegration.repository_id == scan.repository_id,
                APIIntegration.provider == key[0],
                APIIntegration.integration_type == legacy_type,
            )
        )
        if existing is None:
            db.add(
                APIIntegration(
                    repository_id=scan.repository_id,
                    provider=key[0],
                    integration_type=legacy_type,
                    base_url=base_url,
                )
            )
        elif existing.base_url is None and base_url:
            existing.base_url = base_url


def execute_repository_scan(
    db: Session,
    scan_id: UUID,
    *,
    scanner_factory=None,
    settings: Settings | None = None,
    clone_executor: GitCloneExecutor | None = None,
) -> RepositoryScan | None:
    """Run one scan job to completion/failure (idempotent claim).

    Raises :class:`TransientScanError` after resetting the job to
    PENDING for retryable infrastructure failures (workspace I/O).
    """
    settings = settings or get_settings()
    scan = db.get(RepositoryScan, scan_id)
    if scan is None:
        logger.warning("Scan job not found", extra={"scan_id": str(scan_id)})
        return None
    if scan.status in (RepositoryScanStatus.COMPLETED, RepositoryScanStatus.FAILED):
        return scan
    if scan.status == RepositoryScanStatus.PROCESSING:
        if not _is_stale_processing(scan, settings):
            return scan
        # Reclaim a wedged job (worker died mid-scan) so this execution
        # can claim it again via the normal PENDING -> PROCESSING path.
        logger.warning(
            "Reclaiming stale PROCESSING scan",
            extra={"scan_id": str(scan.id)},
        )
        reclaimed = db.execute(
            update(RepositoryScan)
            .where(
                RepositoryScan.id == scan.id,
                RepositoryScan.status == RepositoryScanStatus.PROCESSING,
            )
            .values(
                status=RepositoryScanStatus.PENDING,
                progress=0,
            )
        )
        db.commit()
        if reclaimed.rowcount != 1:
            db.refresh(scan)
            return scan
        db.refresh(scan)

    claimed = db.execute(
        update(RepositoryScan)
        .where(
            RepositoryScan.id == scan.id,
            RepositoryScan.status == RepositoryScanStatus.PENDING,
        )
        .values(
            status=RepositoryScanStatus.PROCESSING,
            started_at=datetime.now(UTC),
            error_message=None,
            progress=5,
        )
    )
    db.commit()
    if claimed.rowcount != 1:
        db.refresh(scan)
        return scan
    db.refresh(scan)

    import_job = (
        db.get(RepositoryImport, scan.repository_import_id)
        if scan.repository_import_id
        else None
    )
    repository = db.get(Repository, scan.repository_id)
    if (
        repository is None
        or import_job is None
        or import_job.status != RepositoryImportStatus.COMPLETED
        or not (import_job.workspace_id or scan.workspace_id)
    ):
        return _fail_scan(db, scan, "Imported repository workspace is not available")

    executor = clone_executor or GitCloneExecutor(settings)
    workspace_id = import_job.workspace_id or scan.workspace_id
    try:
        workspace = executor.workspace_path(workspace_id)  # type: ignore[arg-type]
    except InvalidWorkspaceIdError:
        return _fail_scan(db, scan, "Imported repository workspace is not available")
    if not workspace.exists() or not workspace.is_dir():
        return _fail_scan(db, scan, "Imported repository workspace is not available")

    factory = scanner_factory or _default_scanner_factory(settings)
    scanner: RepositoryScanner = factory()
    last_progress = 5

    def _progress(pct: int, _stage: str) -> None:
        nonlocal last_progress
        if pct - last_progress < 5 and pct != 100:
            return
        last_progress = pct
        try:
            scan.progress = pct
            db.commit()
        except Exception:  # noqa: BLE001 - progress is best-effort
            db.rollback()

    try:
        report = scanner.scan(
            Path(workspace),
            repository_id=str(scan.repository_id),
            scan_id=str(scan.id),
            progress_callback=_progress,
        )
    except ScanLimitExceeded:
        return _fail_scan(db, scan, "Repository scan timed out or exceeded scan limits")
    except OSError:
        _reset_to_pending(db, scan)
        raise TransientScanError("Repository workspace I/O failed") from None
    except Exception:  # noqa: BLE001 - never leak internals into the job row
        logger.warning(
            "Unexpected repository scan failure", extra={"scan_id": str(scan.id)}
        )
        return _fail_scan(db, scan, "Repository scan failed unexpectedly")

    try:
        try:
            _persist_findings(db, scan, report)
        except IntegrityError:
            # A duplicate dedup_key slipped through (e.g. re-execution):
            # drop already-persisted findings for this scan and rewrite.
            db.rollback()
            db.query(ScanFinding).filter(ScanFinding.scan_id == scan.id).delete()
            db.commit()
            _persist_findings(db, scan, report)
    except Exception:  # noqa: BLE001 - never wedge in PROCESSING
        db.rollback()
        logger.warning(
            "Failed to persist scan findings",
            extra={"scan_id": str(scan.id)},
        )
        return _fail_scan(db, scan, "Repository scan failed while saving results")

    scan.status = RepositoryScanStatus.COMPLETED
    scan.progress = 100
    scan.languages = report.languages
    scan.files_scanned = report.files_scanned
    scan.files_skipped = report.files_skipped
    scan.files_failed = report.files_failed
    scan.total_findings = report.total_findings
    scan.api_integrations = report.api_integrations
    scan.http_requests = report.http_requests
    scan.sdk_dependencies = report.sdk_dependencies
    scan.unresolved_findings = report.unresolved_findings
    scan.duration_seconds = report.duration_seconds
    scan.error_message = None
    scan.completed_at = datetime.now(UTC)
    try:
        db.commit()
    except Exception:  # noqa: BLE001 - never wedge in PROCESSING
        db.rollback()
        logger.warning(
            "Failed to finalize scan job",
            extra={"scan_id": str(scan.id)},
        )
        return _fail_scan(db, scan, "Repository scan failed while saving results")
    db.refresh(scan)
    logger.info(
        "Repository scan completed",
        extra={
            "scan_id": str(scan.id),
            "repository_id": str(scan.repository_id),
            "total_findings": scan.total_findings,
        },
    )
    return scan
