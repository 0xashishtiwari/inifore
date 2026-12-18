"""Monitoring-agent endpoints (authenticated, ownership enforced).

Per-repository routes are mounted under both
``/github/repositories/{id}/…`` and ``/repositories/{id}/…`` (mirroring
the scan routes).  Cross-repository routes live under ``/monitoring/…``.

Starting an agent analysis, a check, or PR creation never does slow
work in-request: each queues a Celery task and returns 202.
"""

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.models.monitored_api import ApiChangeEvent, MonitoredAPI, PullRequestRecord
from app.models.repository import Repository
from app.models.repository_scan import RepositoryScanStatus
from app.models.user import User
from app.schemas.monitoring import (
    AgentAnalysisStartedResponse,
    ApproveRequest,
    ApproveResultResponse,
    ChangeEventResponse,
    CheckNowResponse,
    CreateMonitorSourceRequest,
    CreatePullRequestResponse,
    MonitoredAPIResponse,
    MonitoringSummaryResponse,
    MonitorSourceResponse,
    PaginatedChangesResponse,
    PaginatedMonitoredApisResponse,
    PaginatedPullRequestsResponse,
    PullRequestResponseModel,
    UpdateMonitorSourceRequest,
)
from app.services import monitoring_service as monitoring
from app.services import repository_scan_service as scan_service
from app.workers.monitoring_tasks import (
    check_monitored_api_task,
    create_pull_request_for_change,
    run_monitoring_analysis,
)

router = APIRouter(tags=["monitoring"])
lookup_router = APIRouter(tags=["monitoring"])

_MAX_LIMIT = 200


def _not_found(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


def _pagination(limit, offset, page, page_size) -> tuple[int, int]:
    if page is not None:
        size = max(1, min(page_size or limit or 50, _MAX_LIMIT))
        return size, max(0, (page - 1) * size)
    size = max(1, min(limit if limit is not None else 50, _MAX_LIMIT))
    return size, max(0, offset or 0)


def _repo_name(db: Session, repository_id: UUID) -> str | None:
    repo = db.get(Repository, repository_id)
    return repo.full_name if repo is not None else None


def monitored_to_response(db: Session, row: MonitoredAPI) -> MonitoredAPIResponse:
    data = MonitoredAPIResponse.model_validate(row)
    data.repository_full_name = _repo_name(db, row.repository_id)
    data.sources = [MonitorSourceResponse.model_validate(s) for s in (row.sources or [])]
    return data


def change_to_response(db: Session, event: ApiChangeEvent) -> ChangeEventResponse:
    data = ChangeEventResponse.model_validate(event)
    data.repository_full_name = _repo_name(db, event.repository_id)
    api = db.get(MonitoredAPI, event.monitored_api_id)
    data.service_name = api.service_name if api is not None else None
    return data


def pr_to_response(db: Session, record: PullRequestRecord) -> PullRequestResponseModel:
    data = PullRequestResponseModel.model_validate(record)
    data.repository_full_name = _repo_name(db, record.repository_id)
    return data


def _queue_or_503(task, arg: str, what: str) -> None:
    try:
        task.delay(arg)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"Could not queue {what}; please retry",
        ) from exc


# --- Agent analysis -----------------------------------------------------------


@router.post(
    "/{repository_id}/scans/{scan_id}/agent-analysis",
    response_model=AgentAnalysisStartedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def start_agent_analysis(
    repository_id: UUID,
    scan_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> AgentAnalysisStartedResponse:
    """Queue the monitoring agent over a completed scan."""
    try:
        scan = scan_service.get_repository_scan(
            db, user_id=current_user.id, repository_id=repository_id, scan_id=scan_id
        )
    except (scan_service.RepositoryScanTargetNotFound, Exception) as exc:
        from app.services.repository_import_service import (
            RepositoryImportTargetNotFound,
        )

        if isinstance(
            exc,
            (scan_service.RepositoryScanTargetNotFound, RepositoryImportTargetNotFound),
        ):
            raise _not_found(exc) from exc
        raise
    if scan.status != RepositoryScanStatus.COMPLETED:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Agent analysis requires a completed scan",
        )
    _queue_or_503(run_monitoring_analysis, str(scan.id), "the monitoring analysis")
    return AgentAnalysisStartedResponse(
        scan_id=scan.id, repository_id=repository_id, status="queued"
    )


# --- Monitored APIs -------------------------------------------------------------


@router.get(
    "/{repository_id}/monitored-apis",
    response_model=PaginatedMonitoredApisResponse,
)
def list_repo_monitored_apis(
    repository_id: UUID,
    approval_status: str | None = Query(default=None),
    agent_verdict: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PaginatedMonitoredApisResponse:
    """List agent candidates and approved APIs for one repository."""
    size, off = _pagination(limit, offset, page, page_size)
    try:
        rows, total = monitoring.list_monitored_apis(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            approval_status=approval_status,
            agent_verdict=agent_verdict,
            limit=size,
            offset=off,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return PaginatedMonitoredApisResponse(
        items=[monitored_to_response(db, r) for r in rows],
        total=total,
        limit=size,
        offset=off,
        repository_id=repository_id,
    )


@router.get(
    "/{repository_id}/monitored-apis/{monitored_api_id}",
    response_model=MonitoredAPIResponse,
)
def get_repo_monitored_api(
    repository_id: UUID,
    monitored_api_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MonitoredAPIResponse:
    try:
        row = monitoring.get_owned_monitored_api(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            monitored_api_id=monitored_api_id,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return monitored_to_response(db, row)


@router.post(
    "/{repository_id}/monitored-apis/approve",
    response_model=ApproveResultResponse,
)
def approve_monitored_apis(
    repository_id: UUID,
    request: ApproveRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> ApproveResultResponse:
    """Approve selected candidates (creates their monitoring snapshots)."""
    try:
        approved, skipped = monitoring.approve_many(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            ids=request.ids,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return ApproveResultResponse(
        approved=[monitored_to_response(db, r) for r in approved],
        approved_count=len(approved),
        skipped_count=skipped,
    )


@router.post(
    "/{repository_id}/monitored-apis/{monitored_api_id}/approve",
    response_model=MonitoredAPIResponse,
)
def approve_one_monitored_api(
    repository_id: UUID,
    monitored_api_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MonitoredAPIResponse:
    """Approve one candidate (snapshot + start monitoring)."""
    try:
        row = monitoring.get_owned_monitored_api(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            monitored_api_id=monitored_api_id,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    scan = db.get(type(row.scan), row.scan_id) if row.scan_id else None
    monitoring.approve_monitored_api(db, row, scan)
    return monitored_to_response(db, row)


@router.post(
    "/{repository_id}/monitored-apis/{monitored_api_id}/reject",
    response_model=MonitoredAPIResponse,
)
def reject_one_monitored_api(
    repository_id: UUID,
    monitored_api_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MonitoredAPIResponse:
    try:
        row = monitoring.get_owned_monitored_api(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            monitored_api_id=monitored_api_id,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    monitoring.reject_monitored_api(db, row)
    return monitored_to_response(db, row)


@router.post(
    "/{repository_id}/monitored-apis/{monitored_api_id}/pause",
    response_model=MonitoredAPIResponse,
)
def pause_monitored_api(
    repository_id: UUID,
    monitored_api_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MonitoredAPIResponse:
    try:
        row = monitoring.get_owned_monitored_api(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            monitored_api_id=monitored_api_id,
        )
        monitoring.set_monitoring_paused(db, row, paused=True)
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return monitored_to_response(db, row)


@router.post(
    "/{repository_id}/monitored-apis/{monitored_api_id}/resume",
    response_model=MonitoredAPIResponse,
)
def resume_monitored_api(
    repository_id: UUID,
    monitored_api_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MonitoredAPIResponse:
    try:
        row = monitoring.get_owned_monitored_api(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            monitored_api_id=monitored_api_id,
        )
        monitoring.set_monitoring_paused(db, row, paused=False)
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return monitored_to_response(db, row)


@router.post(
    "/{repository_id}/monitored-apis/{monitored_api_id}/check",
    response_model=CheckNowResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def check_monitored_api_now(
    repository_id: UUID,
    monitored_api_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CheckNowResponse:
    """Queue an immediate check of this API's sources."""
    try:
        row = monitoring.get_owned_monitored_api(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            monitored_api_id=monitored_api_id,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    _queue_or_503(check_monitored_api_task, str(row.id), "the API check")
    return CheckNowResponse(monitored_api_id=row.id, status="queued")


# --- Sources -----------------------------------------------------------------------


@router.get(
    "/{repository_id}/monitored-apis/{monitored_api_id}/sources",
    response_model=list[MonitorSourceResponse],
)
def list_monitor_sources(
    repository_id: UUID,
    monitored_api_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> list[MonitorSourceResponse]:
    try:
        rows = monitoring.list_sources(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            monitored_api_id=monitored_api_id,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return [MonitorSourceResponse.model_validate(s) for s in rows]


@router.post(
    "/{repository_id}/monitored-apis/{monitored_api_id}/sources",
    response_model=MonitorSourceResponse,
    status_code=status.HTTP_201_CREATED,
)
def create_monitor_source(
    repository_id: UUID,
    monitored_api_id: UUID,
    request: CreateMonitorSourceRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MonitorSourceResponse:
    try:
        source = monitoring.add_source(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            monitored_api_id=monitored_api_id,
            source_type=request.source_type,
            source_url=request.source_url,
            label=request.label,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return MonitorSourceResponse.model_validate(source)


@router.patch(
    "/{repository_id}/monitored-apis/{monitored_api_id}/sources/{source_id}",
    response_model=MonitorSourceResponse,
)
def patch_monitor_source(
    repository_id: UUID,
    monitored_api_id: UUID,
    source_id: UUID,
    request: UpdateMonitorSourceRequest,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MonitorSourceResponse:
    try:
        source = monitoring.get_owned_source(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            monitored_api_id=monitored_api_id,
            source_id=source_id,
        )
        monitoring.update_source(db, source, **request.model_dump(exclude_unset=True))
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)
        ) from exc
    return MonitorSourceResponse.model_validate(source)


@router.delete(
    "/{repository_id}/monitored-apis/{monitored_api_id}/sources/{source_id}",
    status_code=status.HTTP_204_NO_CONTENT,
)
def delete_monitor_source(
    repository_id: UUID,
    monitored_api_id: UUID,
    source_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> Response:
    try:
        source = monitoring.get_owned_source(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            monitored_api_id=monitored_api_id,
            source_id=source_id,
        )
        monitoring.delete_source(db, source)
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Changes & pull requests ---------------------------------------------------------


@router.get(
    "/{repository_id}/api-changes", response_model=PaginatedChangesResponse
)
def list_repo_changes(
    repository_id: UUID,
    severity: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PaginatedChangesResponse:
    size, off = _pagination(limit, offset, page, page_size)
    try:
        rows, total = monitoring.list_change_events(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            severity=severity,
            status=status_filter,
            limit=size,
            offset=off,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return PaginatedChangesResponse(
        items=[change_to_response(db, e) for e in rows],
        total=total,
        limit=size,
        offset=off,
        repository_id=repository_id,
    )


@router.post(
    "/{repository_id}/api-changes/{change_id}/create-pr",
    response_model=CreatePullRequestResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_pr_for_change(
    repository_id: UUID,
    change_id: UUID,
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> CreatePullRequestResponse:
    """Queue opening a GitHub PR describing this change."""
    try:
        event = monitoring.get_owned_change_event(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            change_id=change_id,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    _queue_or_503(
        create_pull_request_for_change, str(event.id), "pull request creation"
    )
    return CreatePullRequestResponse(change_event_id=event.id, status="queued")


@router.get(
    "/{repository_id}/pull-requests",
    response_model=PaginatedPullRequestsResponse,
)
def list_repo_pull_requests(
    repository_id: UUID,
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PaginatedPullRequestsResponse:
    size, off = _pagination(limit, offset, page, page_size)
    try:
        rows, total = monitoring.list_pull_requests(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            limit=size,
            offset=off,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return PaginatedPullRequestsResponse(
        items=[pr_to_response(db, r) for r in rows],
        total=total,
        limit=size,
        offset=off,
        repository_id=repository_id,
    )


# --- Cross-repository lookup (/monitoring/…) -------------------------------------------


@lookup_router.get("/summary", response_model=MonitoringSummaryResponse)
def get_monitoring_summary(
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> MonitoringSummaryResponse:
    """Counts across all of the user's repositories."""
    return MonitoringSummaryResponse(
        **monitoring.monitoring_summary(db, user_id=current_user.id)
    )


@lookup_router.get(
    "/monitored-apis", response_model=PaginatedMonitoredApisResponse
)
def list_all_monitored_apis(
    repository_id: UUID | None = Query(default=None),  # noqa: B008
    approval_status: str | None = Query(default=None),
    agent_verdict: str | None = Query(default=None),
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PaginatedMonitoredApisResponse:
    size, off = _pagination(limit, offset, page, page_size)
    try:
        rows, total = monitoring.list_monitored_apis(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            approval_status=approval_status,
            agent_verdict=agent_verdict,
            limit=size,
            offset=off,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return PaginatedMonitoredApisResponse(
        items=[monitored_to_response(db, r) for r in rows],
        total=total,
        limit=size,
        offset=off,
        repository_id=repository_id,
    )


@lookup_router.get("/api-changes", response_model=PaginatedChangesResponse)
def list_all_changes(
    repository_id: UUID | None = Query(default=None),  # noqa: B008
    severity: str | None = Query(default=None),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PaginatedChangesResponse:
    size, off = _pagination(limit, offset, page, page_size)
    try:
        rows, total = monitoring.list_change_events(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            severity=severity,
            status=status_filter,
            limit=size,
            offset=off,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return PaginatedChangesResponse(
        items=[change_to_response(db, e) for e in rows],
        total=total,
        limit=size,
        offset=off,
        repository_id=repository_id,
    )


@lookup_router.get(
    "/pull-requests", response_model=PaginatedPullRequestsResponse
)
def list_all_pull_requests(
    repository_id: UUID | None = Query(default=None),  # noqa: B008
    limit: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    offset: int | None = Query(default=None, ge=0),
    page: int | None = Query(default=None, ge=1),
    page_size: int | None = Query(default=None, ge=1, le=_MAX_LIMIT),
    current_user: User = Depends(get_current_user),  # noqa: B008
    db: Session = Depends(get_db),  # noqa: B008
) -> PaginatedPullRequestsResponse:
    size, off = _pagination(limit, offset, page, page_size)
    try:
        rows, total = monitoring.list_pull_requests(
            db,
            user_id=current_user.id,
            repository_id=repository_id,
            limit=size,
            offset=off,
        )
    except monitoring.MonitoringTargetNotFound as exc:
        raise _not_found(exc) from exc
    return PaginatedPullRequestsResponse(
        items=[pr_to_response(db, r) for r in rows],
        total=total,
        limit=size,
        offset=off,
        repository_id=repository_id,
    )
