"""Request/response schemas for monitoring-agent endpoints.

Responses are plain views of the monitoring tables; no internal ids
(Celery tasks, workspace paths) are ever exposed.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class AgentAnalysisStartedResponse(BaseModel):
    """Returned when an agent re-analysis is queued for a scan."""

    scan_id: UUID
    repository_id: UUID
    status: str = "queued"


class MonitorSourceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    monitored_api_id: UUID
    source_type: str
    source_url: str
    label: str | None = None
    origin: str = "system"
    is_active: bool = True
    last_checked_at: datetime | None = None
    last_status: str | None = None
    last_error: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class MonitoredAPIResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    repository_full_name: str | None = None
    scan_id: UUID | None = None
    integration_key: str
    service_name: str
    provider_id: str | None = None
    hostname: str | None = None
    base_url: str | None = None
    category: str
    sdk_name: str | None = None
    http_client: str | None = None
    eligibility: str
    agent_verdict: str
    agent_reasoning: str = ""
    agent_confidence: float = 0.5
    agent_model: str | None = None
    importance: str = "UNKNOWN"
    features: list[str] = Field(default_factory=list)
    operations: list[dict[str, Any]] = Field(default_factory=list)
    source_files: list[str] = Field(default_factory=list)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    unresolved_items: list[str] = Field(default_factory=list)
    approval_status: str
    monitoring_status: str
    approved_snapshot: dict[str, Any] | None = None
    approved_at: datetime | None = None
    last_agent_run_at: datetime | None = None
    last_checked_at: datetime | None = None
    last_change_at: datetime | None = None
    sources: list[MonitorSourceResponse] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PaginatedMonitoredApisResponse(BaseModel):
    items: list[MonitoredAPIResponse]
    total: int
    limit: int
    offset: int
    repository_id: UUID | None = None


class ApproveRequest(BaseModel):
    """Bulk-approve body: ids of candidates to approve."""

    ids: list[UUID] = Field(default_factory=list)


class ApproveResultResponse(BaseModel):
    approved: list[MonitoredAPIResponse] = Field(default_factory=list)
    approved_count: int = 0
    skipped_count: int = 0


class CreateMonitorSourceRequest(BaseModel):
    source_type: str = "custom"
    source_url: str
    label: str | None = None


class UpdateMonitorSourceRequest(BaseModel):
    source_type: str | None = None
    source_url: str | None = None
    label: str | None = None
    is_active: bool | None = None


class CheckNowResponse(BaseModel):
    monitored_api_id: UUID
    status: str = "queued"


class ChangeEventResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    monitored_api_id: UUID
    monitor_source_id: UUID | None = None
    repository_id: UUID
    repository_full_name: str | None = None
    service_name: str | None = None
    change_type: str
    severity: str
    summary: str
    details: list[dict[str, Any]] = Field(default_factory=list)
    status: str
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PaginatedChangesResponse(BaseModel):
    items: list[ChangeEventResponse]
    total: int
    limit: int
    offset: int
    repository_id: UUID | None = None


class PullRequestResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    repository_full_name: str | None = None
    monitored_api_id: UUID
    change_event_id: UUID | None = None
    branch_name: str
    base_branch: str
    title: str
    body: str = ""
    file_path: str
    pr_url: str | None = None
    pr_number: int | None = None
    commit_sha: str | None = None
    status: str
    error_message: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PaginatedPullRequestsResponse(BaseModel):
    items: list[PullRequestResponseModel]
    total: int
    limit: int
    offset: int
    repository_id: UUID | None = None


class CreatePullRequestResponse(BaseModel):
    change_event_id: UUID
    status: str = "queued"


class ContractSnapshotResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    monitored_api_id: UUID
    monitor_source_id: UUID | None = None
    repository_id: UUID
    source_url: str
    contract_type: str
    discovery_method: str
    content_hash: str
    normalized_hash: str
    contract_version: str | None = None
    fingerprint: dict[str, Any] = Field(default_factory=dict)
    normalized_contract: dict[str, Any] | None = None
    normalized_truncated: bool = False
    is_baseline: bool = False
    fetched_at: datetime | None = None
    created_at: datetime | None = None


class PaginatedContractsResponse(BaseModel):
    items: list[ContractSnapshotResponse]
    total: int
    limit: int
    offset: int
    repository_id: UUID | None = None


class DiscoveryAttemptResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    monitored_api_id: UUID
    monitor_source_id: UUID | None = None
    candidate_url: str
    discovery_method: str
    status: str
    error_message: str | None = None
    content_hash: str | None = None
    normalized_hash: str | None = None
    contract_type: str | None = None
    snapshot_id: UUID | None = None
    http_status: int | None = None
    attempted_at: datetime | None = None
    created_at: datetime | None = None


class PaginatedAttemptsResponse(BaseModel):
    items: list[DiscoveryAttemptResponse]
    total: int
    limit: int
    offset: int
    repository_id: UUID | None = None


class StartDiscoveryResponse(BaseModel):
    monitored_api_id: UUID
    status: str = "queued"


class CreateContractRequest(BaseModel):
    source_url: str
    source_type: str | None = None


class MonitoringSummaryResponse(BaseModel):
    """Cross-repository counts for the dashboard overview."""

    pending_review: int = 0
    monitoring: int = 0
    paused: int = 0
    rejected: int = 0
    new_changes: int = 0
    breaking_changes: int = 0
    pull_requests_created: int = 0
    pull_requests_failed: int = 0
    agent_llm_enabled: bool = False
    agent_model: str | None = None
