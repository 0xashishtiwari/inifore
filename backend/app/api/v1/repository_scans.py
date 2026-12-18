"""Repository scan endpoints (authenticated).

Routes are plain ``def`` (blocking DB work in the threadpool).
Scanning never happens in-request: creation persists a PENDING job
and queues the Celery task.  Responses never expose filesystem
paths, workspace identifiers, Celery ids, or tokens.  Every endpoint
enforces authentication and repository ownership.
"""

from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.repository_scan import RepositoryScan
from app.models.user import User
from app.schemas.repository_scans import (
    PaginatedFindingsResponse,
    PaginatedScansResponse,
    RepositoryScanResponse,
    ScanFindingResponse,
    ScanReportResponse,
    ScanSummaryResponse,
    StartRepositoryScanRequest,
    finding_to_response,
    scan_to_response,
    summary_to_response,
)
from app.services import repository_scan_service as scan_service
from app.workers.repository_scan_tasks import scan_repository

router = APIRouter(tags=["repository-scans"])
lookup_router = APIRouter(tags=["repository-scans"])

_MAX_LIMIT = 200


def _resolve_pagination(
    limit: int | None, offset: int | None, page: int | None, page_size: int | None
) -> tuple[int, int]:
    """Accept limit/offset or page/page_size style parameters."""
    if page is not None:
        size = page_size or limit or 50
        size = max(1, min(size, _MAX_LIMIT))
        return size, max(0, (page - 1) * size)
    size = limit if limit is not None else 50
    size = max(1, min(size, _MAX_LIMIT))
    return size, max(0, offset or 0)


def _not_found(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


def _queue_scan(db: Session, scan: RepositoryScan) -> None:
    """Queue the Celery scan task; fail the job cleanly on broker errors."""
    try:
        async_result = scan_repository.delay(str(scan.id))
    except Exception as exc:  # broker unreachable etc.
        scan_service.mark_scan_failed(db, scan.id, "Could not queue the scan task")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Could not queue the scan task; please retry",
        ) from exc
    scan.celery_task_id = async_result.id
    db.commit()
    db.refresh(scan)


@router.post(
    "/{repository_id}/scans",
    response_model=RepositoryScanResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_repository_scan(
    repository_id: UUID,
    response: Response,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
    request: StartRepositoryScanRequest | None = Body(default=None),  # noqa: B008
) -> RepositoryScanResponse:
    """Start (or return the active) scan of an imported repository."""
    try:
        scan, created, _job = scan_service.create_repository_scan(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            import_id=request.import_id if request else None,
        )
    except scan_service.RepositoryScanImportNotReady as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    except (
        scan_service.RepositoryScanTargetNotFound,
        scan_service.RepositoryScanImportNotFound,
    ) as exc:
        raise _not_found(exc) from exc
    except Exception as exc:
        # load_owned_repository raises the import service's NotFound.
        from app.services.repository_import_service import (
            RepositoryImportTargetNotFound,
        )

        if isinstance(exc, RepositoryImportTargetNotFound):
            raise _not_found(exc) from exc
        raise

    if not created:
        response.status_code = status.HTTP_200_OK
        return scan_to_response(scan)

    _queue_scan(db, scan)
    return scan_to_response(scan)


@router.get("/{repository_id}/scans/latest", response_model=RepositoryScanResponse)
def get_latest_repository_scan(
    repository_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> RepositoryScanResponse:
    """Return the most recent scan for a repository (404 if none)."""
    try:
        scan = scan_service.get_latest_scan(
            db, user_id=current_user.id, repository_id=repository_id
        )
    except Exception as exc:
        from app.services.repository_import_service import (
            RepositoryImportTargetNotFound,
        )
        from app.services.repository_scan_service import (
            RepositoryScanTargetNotFound,
        )

        if isinstance(
            exc, (RepositoryImportTargetNotFound, RepositoryScanTargetNotFound)
        ):
            raise _not_found(exc) from exc
        raise
    return scan_to_response(scan)


@router.get(
    "/{repository_id}/scans",
    response_model=PaginatedScansResponse,
)
def list_repository_scans(
    repository_id: UUID,
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PaginatedScansResponse:
    """Return paginated scan history for a repository (newest first)."""
    size, off = _resolve_pagination(limit, offset, page, page_size)
    try:
        rows, total = scan_service.list_repository_scans(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            limit=size,
            offset=off,
        )
    except Exception as exc:
        from app.services.repository_import_service import (
            RepositoryImportTargetNotFound,
        )

        if isinstance(exc, RepositoryImportTargetNotFound):
            raise _not_found(exc) from exc
        raise
    return PaginatedScansResponse(
        items=[scan_to_response(s) for s in rows],
        scans=[scan_to_response(s) for s in rows],
        total=total,
        limit=size,
        offset=off,
        repository_id=repository_id,
    )


@router.get("/{repository_id}/scans/{scan_id}", response_model=RepositoryScanResponse)
def get_repository_scan_status(
    repository_id: UUID,
    scan_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> RepositoryScanResponse:
    """Return one scan job's status for an owned repository."""
    try:
        scan = scan_service.get_repository_scan(
            db, user_id=current_user.id, repository_id=repository_id, scan_id=scan_id
        )
    except Exception as exc:
        from app.services.repository_import_service import (
            RepositoryImportTargetNotFound,
        )
        from app.services.repository_scan_service import (
            RepositoryScanTargetNotFound,
        )

        if isinstance(
            exc, (RepositoryImportTargetNotFound, RepositoryScanTargetNotFound)
        ):
            raise _not_found(exc) from exc
        raise
    return scan_to_response(scan)


@router.get(
    "/{repository_id}/scans/{scan_id}/summary",
    response_model=ScanSummaryResponse,
)
def get_repository_scan_summary(
    repository_id: UUID,
    scan_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ScanSummaryResponse:
    """Return the aggregate summary of one scan."""
    try:
        summary = scan_service.get_scan_summary(
            db, user_id=current_user.id, repository_id=repository_id, scan_id=scan_id
        )
    except Exception as exc:
        from app.services.repository_import_service import (
            RepositoryImportTargetNotFound,
        )
        from app.services.repository_scan_service import (
            RepositoryScanTargetNotFound,
        )

        if isinstance(
            exc, (RepositoryImportTargetNotFound, RepositoryScanTargetNotFound)
        ):
            raise _not_found(exc) from exc
        raise
    return summary_to_response(summary)


@router.get(
    "/{repository_id}/scans/{scan_id}/findings",
    response_model=PaginatedFindingsResponse,
)
def list_scan_findings(
    repository_id: UUID,
    scan_id: UUID,
    language: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    provider_name: str | None = Query(default=None),
    integration_type: str | None = Query(default=None),
    resolution_status: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    detection_method: str | None = Query(default=None),
    http_method: str | None = Query(default=None),
    type_filter: str | None = Query(default=None, alias="type"),
    method_filter: str | None = Query(default=None, alias="method"),
    classification: str | None = Query(default=None),
    api_classification: str | None = Query(default=None),
    hostname: str | None = Query(default=None),
    min_confidence: float | None = Query(default=None, ge=0, le=1),
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PaginatedFindingsResponse:
    """Return paginated, filterable findings for one scan."""
    size, off = _resolve_pagination(limit, offset, page, page_size)
    try:
        rows, total, _scan = scan_service.list_scan_findings(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            scan_id=scan_id,
            language=language,
            provider_name=provider_name or provider,
            integration_type=integration_type or type_filter,
            resolution_status=resolution_status or status_filter,
            detection_method=detection_method,
            http_method=http_method or method_filter,
            classification=api_classification or classification,
            hostname=hostname,
            min_confidence=min_confidence,
            limit=size,
            offset=off,
        )
    except Exception as exc:
        from app.services.repository_import_service import (
            RepositoryImportTargetNotFound,
        )
        from app.services.repository_scan_service import (
            RepositoryScanTargetNotFound,
        )

        if isinstance(
            exc, (RepositoryImportTargetNotFound, RepositoryScanTargetNotFound)
        ):
            raise _not_found(exc) from exc
        raise
    return PaginatedFindingsResponse(
        items=[finding_to_response(f) for f in rows],
        findings=[finding_to_response(f) for f in rows],
        total=total,
        limit=size,
        offset=off,
        scan_id=scan_id,
        repository_id=repository_id,
    )


@router.get(
    "/{repository_id}/scans/{scan_id}/report",
    response_model=ScanReportResponse,
)
def get_repository_scan_report(
    repository_id: UUID,
    scan_id: UUID,
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ScanReportResponse:
    """Return the structured scan report (summary + findings page)."""
    size, off = _resolve_pagination(limit, offset, page, page_size)
    try:
        summary = scan_service.get_scan_summary(
            db, user_id=current_user.id, repository_id=repository_id, scan_id=scan_id
        )
        rows, total, _scan = scan_service.list_scan_findings(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            scan_id=scan_id,
            limit=size,
            offset=off,
        )
    except Exception as exc:
        from app.services.repository_import_service import (
            RepositoryImportTargetNotFound,
        )
        from app.services.repository_scan_service import (
            RepositoryScanTargetNotFound,
        )

        if isinstance(
            exc, (RepositoryImportTargetNotFound, RepositoryScanTargetNotFound)
        ):
            raise _not_found(exc) from exc
        raise
    return ScanReportResponse(
        repository_id=repository_id,
        scan_id=scan_id,
        scan_status=summary["status"],
        status=summary["status"],
        languages=summary.get("languages") or {},
        detected_languages=summary.get("detected_languages") or [],
        files_scanned=summary.get("files_scanned", 0),
        files_skipped=summary.get("files_skipped", 0),
        files_failed=summary.get("files_failed", 0),
        api_integrations=summary.get("api_integrations", 0),
        http_requests=summary.get("http_requests", 0),
        sdk_dependencies=summary.get("sdk_dependencies", 0),
        sdks_detected=summary.get("sdks_detected") or [],
        sdk_integrations_used=summary.get("sdk_integrations_used", 0),
        direct_http_integrations=summary.get("direct_http_integrations", 0),
        external_asset_providers=summary.get("external_asset_providers", 0),
        external_links=summary.get("external_links", 0),
        unknown_external_findings=summary.get("unknown_external_findings", 0),
        unused_sdk_dependencies=summary.get("unused_sdk_dependencies", 0),
        critical_high_integrations=summary.get("critical_high_integrations", 0),
        integration_category_counts=summary.get("integration_category_counts") or {},
        integrations=summary.get("integrations") or [],
        unresolved_findings=summary.get("unresolved_findings", 0),
        total_findings=summary.get("total_findings", 0),
        duration_seconds=summary.get("duration_seconds"),
        findings=[finding_to_response(f) for f in rows],
        findings_total=total,
    )


@router.get(
    "/{repository_id}/scans/{scan_id}/findings/{finding_id}",
    response_model=ScanFindingResponse,
)
def get_scan_finding_details(
    repository_id: UUID,
    scan_id: UUID,
    finding_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ScanFindingResponse:
    """Return one finding with its source evidence and confidence."""
    try:
        finding = scan_service.get_scan_finding(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            scan_id=scan_id,
            finding_id=finding_id,
        )
    except Exception as exc:
        from app.services.repository_import_service import (
            RepositoryImportTargetNotFound,
        )
        from app.services.repository_scan_service import (
            RepositoryScanTargetNotFound,
        )

        if isinstance(
            exc, (RepositoryImportTargetNotFound, RepositoryScanTargetNotFound)
        ):
            raise _not_found(exc) from exc
        raise
    return finding_to_response(finding)


@router.get(
    "/{repository_id}/findings",
    response_model=PaginatedFindingsResponse,
)
def list_latest_scan_findings(
    repository_id: UUID,
    language: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    provider_name: str | None = Query(default=None),
    integration_type: str | None = Query(default=None),
    resolution_status: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    detection_method: str | None = Query(default=None),
    http_method: str | None = Query(default=None),
    type_filter: str | None = Query(default=None, alias="type"),
    method_filter: str | None = Query(default=None, alias="method"),
    classification: str | None = Query(default=None),
    api_classification: str | None = Query(default=None),
    hostname: str | None = Query(default=None),
    min_confidence: float | None = Query(default=None, ge=0, le=1),
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PaginatedFindingsResponse:
    """Return findings of the repository's most recent scan."""
    try:
        scan = scan_service.get_latest_scan(
            db, user_id=current_user.id, repository_id=repository_id
        )
    except Exception as exc:
        from app.services.repository_import_service import (
            RepositoryImportTargetNotFound,
        )
        from app.services.repository_scan_service import (
            RepositoryScanTargetNotFound,
        )

        if isinstance(
            exc, (RepositoryImportTargetNotFound, RepositoryScanTargetNotFound)
        ):
            raise _not_found(exc) from exc
        raise
    size, off = _resolve_pagination(limit, offset, page, page_size)
    rows, total, _scan = scan_service.list_scan_findings(
        db,
        user_id=current_user.id,
        repository_id=repository_id,
        scan_id=scan.id,
        language=language,
        provider_name=provider_name or provider,
        integration_type=integration_type or type_filter,
        resolution_status=resolution_status or status_filter,
        detection_method=detection_method,
        http_method=http_method or method_filter,
        classification=api_classification or classification,
        hostname=hostname,
        min_confidence=min_confidence,
        limit=size,
        offset=off,
    )
    return PaginatedFindingsResponse(
        items=[finding_to_response(f) for f in rows],
        findings=[finding_to_response(f) for f in rows],
        total=total,
        limit=size,
        offset=off,
        scan_id=scan.id,
        repository_id=repository_id,
    )


# --- Top-level scan lookup (ownership still enforced) ------------------------


@lookup_router.get("/scans/{scan_id}", response_model=RepositoryScanResponse)
def get_scan_by_id(
    scan_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> RepositoryScanResponse:
    """Return one scan by id for an owned repository."""
    try:
        scan = scan_service.get_scan_for_user(
            db, user_id=current_user.id, scan_id=scan_id
        )
    except scan_service.RepositoryScanTargetNotFound as exc:
        raise _not_found(exc) from exc
    return scan_to_response(scan)


@lookup_router.get("/scans/{scan_id}/summary", response_model=ScanSummaryResponse)
def get_scan_summary_by_id(
    scan_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ScanSummaryResponse:
    """Return one scan's summary by id for an owned repository."""
    try:
        scan = scan_service.get_scan_for_user(
            db, user_id=current_user.id, scan_id=scan_id
        )
        summary = scan_service.build_summary(db, scan)
    except scan_service.RepositoryScanTargetNotFound as exc:
        raise _not_found(exc) from exc
    return summary_to_response(summary)


@lookup_router.get(
    "/scans/{scan_id}/findings", response_model=PaginatedFindingsResponse
)
def list_findings_by_scan_id(
    scan_id: UUID,
    language: str | None = Query(default=None),
    provider: str | None = Query(default=None),
    provider_name: str | None = Query(default=None),
    integration_type: str | None = Query(default=None),
    resolution_status: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    detection_method: str | None = Query(default=None),
    http_method: str | None = Query(default=None),
    type_filter: str | None = Query(default=None, alias="type"),
    method_filter: str | None = Query(default=None, alias="method"),
    classification: str | None = Query(default=None),
    api_classification: str | None = Query(default=None),
    hostname: str | None = Query(default=None),
    min_confidence: float | None = Query(default=None, ge=0, le=1),
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PaginatedFindingsResponse:
    """Return findings of one scan by id for an owned repository."""
    try:
        scan = scan_service.get_scan_for_user(
            db, user_id=current_user.id, scan_id=scan_id
        )
    except scan_service.RepositoryScanTargetNotFound as exc:
        raise _not_found(exc) from exc
    size, off = _resolve_pagination(limit, offset, page, page_size)
    rows, total, _scan = scan_service.list_scan_findings(
        db,
        user_id=current_user.id,
        repository_id=scan.repository_id,
        scan_id=scan.id,
        language=language,
        provider_name=provider_name or provider,
        integration_type=integration_type or type_filter,
        resolution_status=resolution_status or status_filter,
        detection_method=detection_method,
        http_method=http_method or method_filter,
        classification=api_classification or classification,
        hostname=hostname,
        min_confidence=min_confidence,
        limit=size,
        offset=off,
    )
    return PaginatedFindingsResponse(
        items=[finding_to_response(f) for f in rows],
        findings=[finding_to_response(f) for f in rows],
        total=total,
        limit=size,
        offset=off,
        scan_id=scan.id,
        repository_id=scan.repository_id,
    )


@lookup_router.get("/findings/{finding_id}", response_model=ScanFindingResponse)
def get_finding_by_id(
    finding_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ScanFindingResponse:
    """Return one finding by id for an owned scan."""
    try:
        finding = scan_service.get_finding_for_user(
            db, user_id=current_user.id, finding_id=finding_id
        )
    except scan_service.RepositoryScanTargetNotFound as exc:
        raise _not_found(exc) from exc
    return finding_to_response(finding)
