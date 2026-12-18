"""Request/response schemas for repository scan endpoints.

Responses deliberately exclude internal fields: no filesystem paths,
no workspace identifiers, no Celery task ids, and never any secrets
(evidence is redacted by the scanner before persistence).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.scanner.models import confidence_level


class StartRepositoryScanRequest(BaseModel):
    """Request body for starting a repository scan (all optional)."""

    import_id: UUID | None = None
    repository_import_id: UUID | None = None

    @model_validator(mode="after")
    def _prefer_explicit_import(self) -> StartRepositoryScanRequest:
        if self.import_id is None and self.repository_import_id is not None:
            self.import_id = self.repository_import_id
        return self


class RepositoryScanResponse(BaseModel):
    """Public view of a scan job (no internal paths/identifiers)."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    scan_id: UUID | None = None
    repository_id: UUID
    repository_import_id: UUID | None = None
    import_id: UUID | None = None
    status: str
    progress: int = 0
    commit_sha: str | None = None
    languages: dict[str, int] | None = None
    files_scanned: int = 0
    files_skipped: int = 0
    files_failed: int = 0
    total_findings: int = 0
    api_integrations: int = 0
    http_requests: int = 0
    sdk_dependencies: int = 0
    unresolved_findings: int = 0
    duration_seconds: float | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class HostnameCountResponse(BaseModel):
    """Endpoint count for one third-party hostname."""

    hostname: str
    count: int


class IntegrationOperationResponse(BaseModel):
    finding_id: str
    integration_type: str
    operation: str
    http_method: str | None = None
    endpoint: str | None = None
    source_file: str
    line_number: int
    confidence: float
    evidence: dict[str, Any] = Field(default_factory=dict)


class IntegrationRecordResponse(BaseModel):
    integration_key: str
    service_name: str
    hostname: str | None = None
    base_url: str | None = None
    provider_id: str | None = None
    monitoring_eligibility: str = "NOT_MONITORABLE"
    category: str
    sdk_name: str | None = None
    http_client: str | None = None
    operations: list[IntegrationOperationResponse] = Field(default_factory=list)
    application_features: list[str] = Field(default_factory=list)
    source_files: list[str] = Field(default_factory=list)
    importance: str = "UNKNOWN"
    confidence: float = 0.5
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    unresolved_items: list[str] = Field(default_factory=list)


class ScanSummaryResponse(BaseModel):
    """Aggregate summary of one scan."""

    scan_id: UUID
    repository_id: UUID
    status: str
    progress: int = 0
    languages: dict[str, int] = Field(default_factory=dict)
    detected_languages: list[str] = Field(default_factory=list)
    supported_languages: list[str] = Field(default_factory=list)
    unsupported_languages: list[str] = Field(default_factory=list)
    files_scanned: int = 0
    files_skipped: int = 0
    files_failed: int = 0
    api_integrations: int = 0
    api_integrations_discovered: int = 0
    http_requests: int = 0
    http_requests_discovered: int = 0
    sdk_dependencies: int = 0
    sdks_detected: list[str] = Field(default_factory=list)
    sdk_findings: int = 0
    sdk_integrations_used: int = 0
    direct_http_integrations: int = 0
    external_asset_providers: int = 0
    external_links: int = 0
    unknown_external_findings: int = 0
    unused_sdk_dependencies: int = 0
    critical_high_integrations: int = 0
    unique_confirmed_api_integrations: int = 0
    active_sdk_integrations: int = 0
    sdk_dependency_only_integrations: int = 0
    unique_api_operations: int = 0
    monitorable_integrations: int = 0
    raw_evidence_records: int = 0
    excluded_findings: int = 0
    unresolved_host_findings: int = 0
    framework_utility_dependencies: int = 0
    dependency_findings: int = 0
    classification_counts: dict[str, int] = Field(default_factory=dict)
    integration_category_counts: dict[str, int] = Field(default_factory=dict)
    third_party_findings: int = 0
    hostnames: list[HostnameCountResponse] = Field(default_factory=list)
    integrations: list[IntegrationRecordResponse] = Field(default_factory=list)
    total_findings: int = 0
    unresolved_findings: int = 0
    duration_seconds: float | None = None
    scan_duration: float | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class ScanFindingResponse(BaseModel):
    """Public view of one normalized finding."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    finding_id: UUID
    scan_id: UUID
    repository_id: UUID
    integration_type: str
    provider_name: str | None = None
    provider: str | None = None
    language: str
    framework: str | None = None
    url: str | None = None
    url_template: str | None = None
    original_expression: str | None = None
    http_method: str | None = None
    http_client_library: str | None = None
    sdk_name: str | None = None
    sdk_package: str | None = None
    dependency_version: str | None = None
    source_file: str
    line_number: int
    end_line_number: int | None = None
    function_name: str | None = None
    class_name: str | None = None
    detection_method: str
    resolution_status: str
    api_classification: str = "UNKNOWN_EXTERNAL"
    integration_category: str | None = None
    integration_key: str | None = None
    usage_level: str | None = None
    application_features: list[str] = Field(default_factory=list)
    importance: str = "UNKNOWN"
    hostname: str | None = None
    endpoint_path: str | None = None
    base_url: str | None = None
    classification_reason: str | None = None
    status: str | None = None
    confidence: float = 0.5
    confidence_level: str = "medium"
    evidence: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @model_validator(mode="after")
    def _fill_aliases(self) -> ScanFindingResponse:
        if self.provider is None:
            self.provider = self.provider_name
        if self.status is None:
            self.status = self.resolution_status
        self.confidence_level = confidence_level(self.confidence)
        return self


class PaginatedFindingsResponse(BaseModel):
    """One page of findings plus pagination metadata."""

    items: list[ScanFindingResponse]
    findings: list[ScanFindingResponse] = Field(default_factory=list)
    total: int
    limit: int
    offset: int
    scan_id: UUID
    repository_id: UUID


class PaginatedScansResponse(BaseModel):
    """One page of scan jobs (history) plus pagination metadata."""

    items: list[RepositoryScanResponse]
    scans: list[RepositoryScanResponse] = Field(default_factory=list)
    total: int
    limit: int
    offset: int
    repository_id: UUID


class ScanReportResponse(BaseModel):
    """Structured scan report: summary counters plus findings."""

    repository_id: UUID
    scan_id: UUID
    scan_status: str
    status: str
    languages: dict[str, int] = Field(default_factory=dict)
    detected_languages: list[str] = Field(default_factory=list)
    files_scanned: int = 0
    files_skipped: int = 0
    files_failed: int = 0
    api_integrations: int = 0
    http_requests: int = 0
    sdk_dependencies: int = 0
    sdks_detected: list[str] = Field(default_factory=list)
    sdk_integrations_used: int = 0
    direct_http_integrations: int = 0
    external_asset_providers: int = 0
    external_links: int = 0
    unknown_external_findings: int = 0
    unused_sdk_dependencies: int = 0
    critical_high_integrations: int = 0
    integration_category_counts: dict[str, int] = Field(default_factory=dict)
    integrations: list[IntegrationRecordResponse] = Field(default_factory=list)
    unresolved_findings: int = 0
    total_findings: int = 0
    duration_seconds: float | None = None
    findings: list[ScanFindingResponse] = Field(default_factory=list)
    findings_total: int = 0


def scan_to_response(scan: Any) -> RepositoryScanResponse:
    """Map an ORM scan row to its public response (both import ids)."""
    return RepositoryScanResponse(
        id=scan.id,
        scan_id=scan.id,
        repository_id=scan.repository_id,
        repository_import_id=scan.repository_import_id,
        import_id=scan.repository_import_id,
        status=scan.status,
        progress=scan.progress or 0,
        commit_sha=scan.commit_sha,
        languages=scan.languages,
        files_scanned=scan.files_scanned or 0,
        files_skipped=scan.files_skipped or 0,
        files_failed=scan.files_failed or 0,
        total_findings=scan.total_findings or 0,
        api_integrations=scan.api_integrations or 0,
        http_requests=scan.http_requests or 0,
        sdk_dependencies=scan.sdk_dependencies or 0,
        unresolved_findings=scan.unresolved_findings or 0,
        duration_seconds=scan.duration_seconds,
        error_message=scan.error_message,
        started_at=scan.started_at,
        completed_at=scan.completed_at,
        created_at=scan.created_at,
        updated_at=scan.updated_at,
    )


def finding_to_response(finding: Any) -> ScanFindingResponse:
    """Map an ORM finding row to its public response (aliases filled)."""
    return ScanFindingResponse(
        id=finding.id,
        finding_id=finding.id,
        scan_id=finding.scan_id,
        repository_id=finding.repository_id,
        integration_type=finding.integration_type,
        provider_name=finding.provider_name,
        provider=finding.provider_name,
        language=finding.language,
        framework=finding.framework,
        url=finding.url,
        url_template=finding.url_template,
        original_expression=finding.original_expression,
        http_method=finding.http_method,
        http_client_library=finding.http_client_library,
        sdk_name=finding.sdk_name,
        sdk_package=finding.sdk_package,
        dependency_version=finding.dependency_version,
        source_file=finding.source_file,
        line_number=finding.line_number,
        end_line_number=finding.end_line_number,
        function_name=finding.function_name,
        class_name=finding.class_name,
        detection_method=finding.detection_method,
        resolution_status=finding.resolution_status,
        api_classification=getattr(finding, "api_classification", None)
        or "UNKNOWN_EXTERNAL",
        integration_category=getattr(finding, "integration_category", None),
        integration_key=getattr(finding, "integration_key", None),
        usage_level=getattr(finding, "usage_level", None),
        application_features=getattr(finding, "application_features", None) or [],
        importance=getattr(finding, "importance", None) or "UNKNOWN",
        hostname=getattr(finding, "hostname", None),
        endpoint_path=getattr(finding, "endpoint_path", None),
        base_url=getattr(finding, "base_url", None),
        classification_reason=getattr(finding, "classification_reason", None),
        status=finding.resolution_status,
        confidence=finding.confidence if finding.confidence is not None else 0.5,
        confidence_level=confidence_level(
            finding.confidence if finding.confidence is not None else 0.5
        ),
        evidence=finding.evidence or {},
        created_at=finding.created_at,
        updated_at=finding.updated_at,
    )


def summary_to_response(summary: dict[str, Any]) -> ScanSummaryResponse:
    return ScanSummaryResponse(
        scan_id=summary["scan_id"],
        repository_id=summary["repository_id"],
        status=summary["status"],
        progress=summary.get("progress", 0),
        languages=summary.get("languages") or {},
        detected_languages=summary.get("detected_languages") or [],
        supported_languages=summary.get("supported_languages") or [],
        unsupported_languages=summary.get("unsupported_languages") or [],
        files_scanned=summary.get("files_scanned", 0),
        files_skipped=summary.get("files_skipped", 0),
        files_failed=summary.get("files_failed", 0),
        api_integrations=summary.get("api_integrations", 0),
        api_integrations_discovered=summary.get("api_integrations", 0),
        http_requests=summary.get("http_requests", 0),
        http_requests_discovered=summary.get("http_requests", 0),
        sdk_dependencies=summary.get("sdk_dependencies", 0),
        sdks_detected=summary.get("sdks_detected") or [],
        sdk_findings=summary.get("sdk_findings", 0),
        sdk_integrations_used=summary.get("sdk_integrations_used", 0),
        direct_http_integrations=summary.get("direct_http_integrations", 0),
        external_asset_providers=summary.get("external_asset_providers", 0),
        external_links=summary.get("external_links", 0),
        unknown_external_findings=summary.get("unknown_external_findings", 0),
        unused_sdk_dependencies=summary.get("unused_sdk_dependencies", 0),
        critical_high_integrations=summary.get("critical_high_integrations", 0),
        unique_confirmed_api_integrations=summary.get(
            "unique_confirmed_api_integrations", summary.get("api_integrations", 0)
        ),
        active_sdk_integrations=summary.get(
            "active_sdk_integrations", summary.get("sdk_integrations_used", 0)
        ),
        sdk_dependency_only_integrations=summary.get(
            "sdk_dependency_only_integrations", 0
        ),
        unique_api_operations=summary.get("unique_api_operations", 0),
        monitorable_integrations=summary.get("monitorable_integrations", 0),
        raw_evidence_records=summary.get(
            "raw_evidence_records", summary.get("total_findings", 0)
        ),
        excluded_findings=summary.get("excluded_findings", 0),
        unresolved_host_findings=summary.get("unresolved_host_findings", 0),
        framework_utility_dependencies=summary.get(
            "framework_utility_dependencies", 0
        ),
        classification_counts=summary.get("classification_counts") or {},
        integration_category_counts=summary.get("integration_category_counts") or {},
        third_party_findings=summary.get("third_party_findings", 0),
        hostnames=[
            HostnameCountResponse(**h) for h in (summary.get("hostnames") or [])
        ],
        integrations=[
            IntegrationRecordResponse(**record)
            for record in (summary.get("integrations") or [])
        ],
        dependency_findings=summary.get("dependency_findings", 0),
        total_findings=summary.get("total_findings", 0),
        unresolved_findings=summary.get("unresolved_findings", 0),
        duration_seconds=summary.get("duration_seconds"),
        scan_duration=summary.get("duration_seconds"),
        error_message=summary.get("error_message"),
        started_at=summary.get("started_at"),
        completed_at=summary.get("completed_at"),
        created_at=summary.get("created_at"),
        updated_at=summary.get("updated_at"),
    )
