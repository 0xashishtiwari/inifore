"""Normalized finding schema shared by every language adapter.

Adapters produce :class:`NormalizedFinding` values; the orchestrator
deduplicates them and persistence code maps them to ORM rows.  This
module deliberately has no dependency on database or FastAPI code.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class IntegrationType(StrEnum):
    DIRECT_HTTP = "direct_http"
    SDK = "sdk"
    CONFIGURATION = "configuration"
    DEPENDENCY = "dependency"


class DetectionMethod(StrEnum):
    PYTHON_AST = "python_ast"
    TREE_SITTER = "tree_sitter"
    URL_EXTRACTION = "url_extraction"
    CONFIG_ANALYSIS = "config_analysis"
    DEPENDENCY_ANALYSIS = "dependency_analysis"
    SDK_ANALYSIS = "sdk_analysis"
    DATA_FLOW = "data_flow"


class ResolutionStatus(StrEnum):
    CONFIRMED = "confirmed"
    INFERRED = "inferred"
    UNRESOLVED = "unresolved"
    SDK_DETECTED = "sdk_detected"


class ApiClassification(StrEnum):
    """Where an endpoint belongs (see app/scanner/classification.py)."""

    THIRD_PARTY_API = "THIRD_PARTY_API"
    INTERNAL_API = "INTERNAL_API"
    LOCAL_OR_DEVELOPMENT = "LOCAL_OR_DEVELOPMENT"
    CONFIGURATION_OR_DOCUMENTATION = "CONFIGURATION_OR_DOCUMENTATION"
    UNKNOWN_EXTERNAL = "UNKNOWN_EXTERNAL"


class IntegrationCategory(StrEnum):
    API_INTEGRATION = "API_INTEGRATION"
    # SDK package imported/initialized (or only declared as a
    # dependency) without any observed operation: not yet an active
    # integration, shown under "requires review".
    EXTERNAL_SDK = "EXTERNAL_SDK"
    EXTERNAL_ASSET = "EXTERNAL_ASSET"
    EXTERNAL_LINK = "EXTERNAL_LINK"
    CONFIGURATION_OR_DOCUMENTATION = "CONFIGURATION_OR_DOCUMENTATION"
    UNKNOWN_EXTERNAL = "UNKNOWN_EXTERNAL"
    INTERNAL_API = "INTERNAL_API"
    LOCAL_OR_DEVELOPMENT = "LOCAL_OR_DEVELOPMENT"
    # Framework packages (Next.js, React, Django…) and generic utility
    # libraries: infrastructure, never third-party API integrations.
    FRAMEWORK = "FRAMEWORK"
    UTILITY_LIBRARY = "UTILITY_LIBRARY"


class ImportanceLevel(StrEnum):
    CRITICAL = "CRITICAL"
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"
    INFORMATIONAL = "INFORMATIONAL"
    UNKNOWN = "UNKNOWN"


def confidence_level(confidence: float) -> str:
    """Map a 0..1 score to the deterministic level used in evidence/API."""
    if confidence >= 0.85:
        return "high"
    if confidence >= 0.55:
        return "medium"
    return "low"


class NormalizedFinding(BaseModel):
    """One discovered API integration / HTTP call / SDK usage.

    Optional fields stay ``None`` when the source evidence does not
    support them — adapters must never invent values.
    """

    model_config = ConfigDict(extra="ignore")

    finding_id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    repository_id: str | None = None
    scan_id: str | None = None

    integration_type: IntegrationType
    provider_name: str | None = None

    language: str
    framework: str | None = None

    url: str | None = None
    url_template: str | None = None
    original_expression: str | None = None

    http_method: str | None = None
    http_client_library: str | None = None

    sdk_name: str | None = None
    sdk_package: str | None = None
    # Registry provider id resolved during enrichment (in-memory only;
    # recomputed on read, not persisted).
    provider_id: str | None = None
    dependency_version: str | None = None

    source_file: str
    line_number: int
    end_line_number: int | None = None
    function_name: str | None = None
    class_name: str | None = None

    detection_method: DetectionMethod
    resolution_status: ResolutionStatus

    # Endpoint classification (assigned centrally by the orchestrator;
    # adapters leave the UNKNOWN_EXTERNAL default).
    api_classification: ApiClassification = ApiClassification.UNKNOWN_EXTERNAL
    integration_category: IntegrationCategory | None = None
    integration_key: str | None = None
    usage_level: str | None = None
    application_features: list[str] = Field(default_factory=list)
    importance: ImportanceLevel = ImportanceLevel.UNKNOWN
    hostname: str | None = None
    endpoint_path: str | None = None
    base_url: str | None = None
    classification_reason: str | None = None

    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    evidence: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def confidence_level(self) -> str:
        return confidence_level(self.confidence)

    def dedup_key(self) -> tuple[Any, ...]:
        """Stable identity used to collapse duplicate discoveries."""
        return (
            self.integration_type.value,
            (self.provider_name or "").lower(),
            self.language.lower(),
            (self.http_method or "").upper(),
            (self.http_client_library or "").lower(),
            (self.sdk_package or self.sdk_name or "").lower(),
            self.url or self.url_template or "",
            self.source_file.replace("\\", "/"),
            self.line_number,
            self.function_name or "",
            str(self.evidence.get("operation") or "").lower(),
            str(self.usage_level or self.evidence.get("sdk_usage_level") or "").lower(),
        )

    def with_context(
        self, *, repository_id: str | None, scan_id: str | None
    ) -> NormalizedFinding:
        """Return a copy stamped with repository/scan identifiers."""
        return self.model_copy(
            update={"repository_id": repository_id, "scan_id": scan_id}
        )


class IntegrationOperation(BaseModel):
    finding_id: str
    integration_type: str
    operation: str
    http_method: str | None = None
    endpoint: str | None = None
    source_file: str
    line_number: int
    confidence: float
    evidence: dict[str, Any] = Field(default_factory=dict)


class IntegrationRecord(BaseModel):
    integration_key: str
    service_name: str
    hostname: str | None = None
    base_url: str | None = None
    # Registry provider id (e.g. "stripe") when the SDK/hostname maps
    # to a known provider; None for unknown direct-HTTP/SDK services.
    provider_id: str | None = None
    # Whether this integration can be watched for API changes:
    # READY_TO_MONITOR | NEEDS_HOST_RESOLUTION |
    # NEEDS_CONTRACT_DISCOVERY | NEEDS_USER_REVIEW | NOT_MONITORABLE.
    monitoring_eligibility: str = "NOT_MONITORABLE"
    category: IntegrationCategory
    sdk_name: str | None = None
    http_client: str | None = None
    operations: list[IntegrationOperation] = Field(default_factory=list)
    application_features: list[str] = Field(default_factory=list)
    source_files: list[str] = Field(default_factory=list)
    importance: ImportanceLevel = ImportanceLevel.UNKNOWN
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    evidence: list[dict[str, Any]] = Field(default_factory=list)
    unresolved_items: list[str] = Field(default_factory=list)


class ScanReport(BaseModel):
    """Aggregate result of scanning one repository workspace."""

    repository_id: str | None = None
    scan_id: str | None = None
    status: str = "completed"
    languages: dict[str, int] = Field(default_factory=dict)
    detected_languages: list[str] = Field(default_factory=list)
    supported_languages: list[str] = Field(default_factory=list)
    unsupported_languages: list[str] = Field(default_factory=list)
    files_scanned: int = 0
    files_skipped: int = 0
    files_failed: int = 0
    files_discovered: int = 0
    total_findings: int = 0
    api_integrations: int = 0
    http_requests: int = 0
    sdk_dependencies: int = 0
    sdk_findings: int = 0
    sdks_detected: list[str] = Field(default_factory=list)
    dependency_findings: int = 0
    configuration_findings: int = 0
    unresolved_findings: int = 0
    # Findings not in the primary third-party listing (kept in the
    # report/persistence for diagnostics, excluded by default in APIs).
    internal_findings_skipped: int = 0
    third_party_findings: int = 0
    classification_counts: dict[str, int] = Field(default_factory=dict)
    integration_category_counts: dict[str, int] = Field(default_factory=dict)
    sdk_integrations_used: int = 0
    direct_http_integrations: int = 0
    external_asset_providers: int = 0
    external_links: int = 0
    unknown_external_findings: int = 0
    unused_sdk_dependencies: int = 0
    critical_high_integrations: int = 0
    # Deduplicated-entity metrics (see integration_summary_counts).
    unique_api_operations: int = 0
    sdk_dependency_only_integrations: int = 0
    monitorable_integrations: int = 0
    excluded_findings: int = 0
    unresolved_host_findings: int = 0
    framework_utility_dependencies: int = 0
    integrations: list[IntegrationRecord] = Field(default_factory=list)
    duration_seconds: float = 0.0
    errors: list[dict[str, Any]] = Field(default_factory=list)
    findings: list[NormalizedFinding] = Field(default_factory=list)
