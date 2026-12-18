"""Unified evidence collection schema — raw findings before classification.

The scanner adapters produce :class:`~app.scanner.models.NormalizedFinding`
values.  This module converts them into lightweight
:class:`EvidenceRecord` values that downstream analysis (the monitoring
agent) can consume without depending on adapter internals.  Evidence
records carry only what was deterministically extracted from source —
no inferred endpoints, hosts, or capabilities — and every string that
could contain a secret is already redacted by the scanner before
persistence, so evidence is safe to send to an LLM provider.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from urllib.parse import urlparse


class EvidenceType(Enum):
    """Types of evidence collected from source code."""

    IMPORT_STATEMENT = "import_statement"
    SDK_INITIALIZATION = "sdk_initialization"
    SDK_OPERATION = "sdk_operation"
    DIRECT_HTTP_CALL = "direct_http_call"
    CONFIGURATION_REFERENCE = "configuration_reference"
    ENVIRONMENT_VARIABLE = "environment_variable"
    URL_LITERAL = "url_literal"
    STRING_CONCATENATION = "string_concatenation"
    TEMPLATE_STRING = "template_string"
    DEPENDENCY_DECLARATION = "dependency_declaration"
    HTTP_CLIENT_INSTANCE = "http_client_instance"
    FUNCTION_CALL = "function_call"
    MEMBER_ACCESS = "member_access"
    COMMENT_OR_DOC = "comment_or_doc"
    OTHER = "other"


class DetectionMethod(Enum):
    """How the evidence was detected (mirrors scanner.models values)."""

    PYTHON_AST = "python_ast"
    TREE_SITTER = "tree_sitter"
    URL_EXTRACTION = "url_extraction"
    CONFIG_ANALYSIS = "config_analysis"
    DEPENDENCY_ANALYSIS = "dependency_analysis"
    SDK_ANALYSIS = "sdk_analysis"
    DATA_FLOW = "data_flow"


@dataclass
class EvidenceRecord:
    """Raw evidence collected from source code analysis.

    Required fields come first; everything else is optional and stays
    ``None``/empty when the source evidence does not support it —
    adapters must never invent values.
    """

    evidence_id: str
    evidence_type: EvidenceType
    programming_language: str
    source_file: str
    line_number: int
    detection_method: DetectionMethod

    column_number: int | None = None
    end_line_number: int | None = None
    end_column_number: int | None = None

    package_or_module: str | None = None
    sdk_package: str | None = None
    sdk_name: str | None = None
    function_name: str | None = None
    class_name: str | None = None
    http_method: str | None = None

    url: str | None = None
    url_template: str | None = None
    original_expression: str | None = None
    hostname: str | None = None

    config_key_path: str | None = None
    variable_name: str | None = None

    confidence: float = 0.5
    evidence: dict[str, Any] = field(default_factory=dict)
    related_evidence_ids: list[str] = field(default_factory=list)

    # Classification state — set after downstream analysis runs.
    integration_category: str | None = None
    api_classification: str | None = None
    classification_reason: str | None = None
    detection_confidence: float | None = None
    usage_importance: str | None = None
    monitoring_eligibility: str | None = None
    unresolved_reason: str | None = None
    needs_review: bool = False

    def is_url_confirmed(self) -> bool:
        """True when url is an absolute http(s) URL (not a template)."""
        return self.url is not None and self.url.startswith(("http://", "https://"))

    def is_template_unresolved(self) -> bool:
        """True when url_template has unresolved placeholders."""
        if self.url_template is None:
            return False
        return "${" in self.url_template or "{" in self.url_template

    def has_hostname(self) -> bool:
        """True when a hostname was established by evidence."""
        return self.hostname is not None

    def is_sdk_usage(self) -> bool:
        """True when this evidence represents SDK usage."""
        return self.evidence_type in {
            EvidenceType.SDK_INITIALIZATION,
            EvidenceType.SDK_OPERATION,
        }


@dataclass
class EvidenceBatch:
    """A batch of evidence records from scanning one repository."""

    repository_id: str
    scan_id: str
    findings: list[EvidenceRecord] = field(default_factory=list)
    collected_at: str | None = None

    def add(self, record: EvidenceRecord) -> None:
        """Append a record (ids are assigned by the producer)."""
        self.findings.append(record)

    def get_by_type(self, evidence_type: EvidenceType) -> list[EvidenceRecord]:
        """Return all evidence of a given type."""
        return [f for f in self.findings if f.evidence_type == evidence_type]

    def get_confirmed_urls(self) -> list[str]:
        """Return all confirmed absolute URLs."""
        return [f.url for f in self.findings if f.url and f.is_url_confirmed()]

    def get_hostnames(self) -> list[str]:
        """Return all hostnames established by evidence."""
        return [f.hostname for f in self.findings if f.has_hostname()]


def _detection_method(value: Any) -> DetectionMethod:
    """Map a scanner DetectionMethod (or its value) to the evidence enum."""
    raw = getattr(value, "value", value)
    try:
        return DetectionMethod(str(raw).lower())
    except ValueError:
        return DetectionMethod.URL_EXTRACTION


def evidence_from_finding(
    finding: Any,
    evidence_type: EvidenceType | None = None,
    language: str | None = None,
) -> EvidenceRecord:
    """Convert a ``NormalizedFinding`` into an ``EvidenceRecord``.

    Preserves deterministic extraction only: hostname/base identity
    comes from the finding itself (set centrally by classification),
    falling back to the URL when needed.  No values are invented.
    """
    from app.scanner.models import IntegrationType

    type_map = {
        IntegrationType.SDK: EvidenceType.SDK_OPERATION
        if finding.evidence.get("operation") or finding.usage_level == "operation"
        else EvidenceType.SDK_INITIALIZATION,
        IntegrationType.DIRECT_HTTP: EvidenceType.DIRECT_HTTP_CALL,
        IntegrationType.CONFIGURATION: EvidenceType.CONFIGURATION_REFERENCE,
        IntegrationType.DEPENDENCY: EvidenceType.DEPENDENCY_DECLARATION,
    }

    hostname = getattr(finding, "hostname", None)
    if hostname is None and finding.url:
        try:
            hostname = urlparse(finding.url).hostname
        except ValueError:
            hostname = None

    return EvidenceRecord(
        evidence_id=str(finding.finding_id),
        evidence_type=evidence_type or type_map.get(finding.integration_type, EvidenceType.OTHER),
        programming_language=language or finding.language,
        source_file=finding.source_file,
        line_number=finding.line_number,
        detection_method=_detection_method(finding.detection_method),
        end_line_number=finding.end_line_number,
        package_or_module=finding.sdk_package or finding.provider_name,
        sdk_package=finding.sdk_package,
        sdk_name=finding.sdk_name,
        function_name=finding.function_name,
        class_name=finding.class_name,
        http_method=finding.http_method,
        url=finding.url,
        url_template=finding.url_template,
        original_expression=finding.original_expression,
        hostname=hostname,
        config_key_path=finding.evidence.get("config_key_path"),
        variable_name=finding.evidence.get("variable_name"),
        confidence=finding.confidence,
        evidence=dict(finding.evidence) if finding.evidence else {},
        related_evidence_ids=list(finding.evidence.get("related_evidence_ids") or []),
        integration_category=(
            finding.integration_category.value
            if getattr(finding, "integration_category", None) is not None
            else None
        ),
        api_classification=(
            finding.api_classification.value
            if getattr(finding, "api_classification", None) is not None
            else None
        ),
        classification_reason=finding.classification_reason,
        detection_confidence=finding.confidence,
        usage_importance=(
            finding.importance.value
            if getattr(finding, "importance", None) is not None
            else None
        ),
    )


# Backwards-compatible alias used by older internal callers.
def evidence_to_record(finding: Any) -> EvidenceRecord:
    """Alias for :func:`evidence_from_finding` with derived defaults."""
    return evidence_from_finding(finding)
