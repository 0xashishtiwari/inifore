"""Common language-adapter interface.

Every adapter implements :meth:`supports` and :meth:`scan`, receiving
an :class:`AdapterContext` (workspace-relative file path, source text,
language).  Adapters return normalized findings only — persistence and
HTTP concerns never leak into parser code.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.scanner.models import (
    DetectionMethod,
    IntegrationType,
    NormalizedFinding,
    ResolutionStatus,
    confidence_level,
)
from app.scanner.redaction import redact_evidence, redact_text
from app.scanner.sdk_registry import ProviderDef, provider_for_domain
from app.scanner.url_resolution import ResolvedUrl


@dataclass(frozen=True)
class AdapterContext:
    """Everything an adapter needs to scan one file."""

    language: str
    relative_path: str
    source_text: str
    # True when the universal fallback supplements a language adapter
    # that already scanned this file (stricter literal contexts).
    supplemental: bool = False

    @property
    def lines(self) -> list[str]:
        return self.source_text.splitlines()


@dataclass
class AdapterResult:
    findings: list[NormalizedFinding] = field(default_factory=list)
    imports: list[str] = field(default_factory=list)
    constants: dict[str, str] = field(default_factory=dict)
    parse_error: str | None = None
    # Wrapper tracing (custom HTTP abstractions): exported/in-file
    # client instances -> {library, base_url template}, and wrapper
    # functions -> {library, base_url template, url_param_index}.
    # Consumed by the orchestrator for cross-file resolution.
    http_instances: dict[str, dict] = field(default_factory=dict)
    wrapper_functions: dict[str, dict] = field(default_factory=dict)
    module_imports: dict[str, dict[str, str]] = field(default_factory=dict)
    exports: set[str] = field(default_factory=set)


class LanguageAdapter(ABC):
    """Interface implemented by every language adapter."""

    language: str = ""
    detection_method: DetectionMethod = DetectionMethod.TREE_SITTER

    @abstractmethod
    def supports(self, language: str) -> bool:
        """True when this adapter can genuinely parse ``language``."""

    @abstractmethod
    def scan(self, context: AdapterContext) -> AdapterResult:
        """Scan one source file and return normalized findings."""

    # -- shared finding construction ------------------------------------

    def make_finding(
        self,
        context: AdapterContext,
        *,
        integration_type: IntegrationType,
        line_number: int,
        detection_method: DetectionMethod | None = None,
        resolution_status: ResolutionStatus = ResolutionStatus.CONFIRMED,
        confidence: float = 0.9,
        url: str | None = None,
        url_template: str | None = None,
        original_expression: str | None = None,
        http_method: str | None = None,
        http_client_library: str | None = None,
        provider_name: str | None = None,
        sdk_name: str | None = None,
        sdk_package: str | None = None,
        function_name: str | None = None,
        class_name: str | None = None,
        end_line_number: int | None = None,
        evidence: dict | None = None,
        framework: str | None = None,
    ) -> NormalizedFinding:
        """Build a finding with provider inference + redacted evidence."""
        resolved_provider = provider_name
        if resolved_provider is None and url:
            domain_provider = provider_for_domain(url)
            if domain_provider is not None:
                resolved_provider = domain_provider.name
        ev: dict = dict(evidence or {})
        ev.setdefault("pattern", original_expression or "")
        ev["confidence_level"] = confidence_level(confidence)
        if resolved_provider and url and provider_name is None:
            ev.setdefault("provider_inference", "matched_url_domain")
        return NormalizedFinding(
            integration_type=integration_type,
            provider_name=resolved_provider,
            language=context.language,
            framework=framework,
            url=url,
            url_template=url_template or url,
            original_expression=redact_text(original_expression),
            http_method=http_method.upper() if http_method else None,
            http_client_library=http_client_library,
            sdk_name=sdk_name,
            sdk_package=sdk_package,
            source_file=context.relative_path,
            line_number=line_number,
            end_line_number=end_line_number,
            function_name=function_name,
            class_name=class_name,
            detection_method=detection_method or self.detection_method,
            resolution_status=resolution_status,
            confidence=confidence,
            evidence=redact_evidence(ev),
        )

    def finding_from_resolved(
        self,
        context: AdapterContext,
        resolved: ResolvedUrl,
        *,
        line_number: int,
        http_method: str | None,
        http_client_library: str | None,
        function_name: str | None = None,
        class_name: str | None = None,
        end_line_number: int | None = None,
        evidence: dict | None = None,
        detection_method: DetectionMethod | None = None,
    ) -> NormalizedFinding:
        """Build a direct-http finding from a resolved URL expression."""
        if resolved.resolution_status == "confirmed":
            status, conf = ResolutionStatus.CONFIRMED, resolved.confidence
        elif resolved.resolution_status == "inferred":
            status, conf = ResolutionStatus.INFERRED, resolved.confidence
        else:
            status, conf = ResolutionStatus.UNRESOLVED, resolved.confidence
        ev: dict = dict(evidence or {})
        ev["resolution_reason"] = resolved.reason
        if resolved.variables:
            ev["resolved_variables"] = {
                k: redact_text(v) for k, v in resolved.variables.items()
            }
        return self.make_finding(
            context,
            integration_type=IntegrationType.DIRECT_HTTP,
            line_number=line_number,
            detection_method=detection_method,
            resolution_status=status,
            confidence=conf,
            url=resolved.url,
            url_template=resolved.url_template,
            original_expression=resolved.original_expression,
            http_method=http_method,
            http_client_library=http_client_library,
            function_name=function_name,
            class_name=class_name,
            end_line_number=end_line_number,
            evidence=ev,
        )

    def sdk_finding(
        self,
        context: AdapterContext,
        provider: ProviderDef,
        *,
        line_number: int,
        sdk_package: str | None = None,
        operation: str | None = None,
        confidence: float = 0.75,
        function_name: str | None = None,
        class_name: str | None = None,
        evidence: dict | None = None,
    ) -> NormalizedFinding:
        """Build an SDK finding.  Never invents an HTTP URL."""
        ev: dict = dict(evidence or {})
        ev["provider_id"] = provider.provider_id
        if operation:
            ev["operation"] = operation
            ev.setdefault("sdk_usage_level", "operation")
        ev["resolution_reason"] = (
            "SDK usage identified from source evidence; no HTTP URL is "
            "visible in source, so none is claimed"
        )
        return self.make_finding(
            context,
            integration_type=IntegrationType.SDK,
            line_number=line_number,
            detection_method=DetectionMethod.SDK_ANALYSIS,
            resolution_status=ResolutionStatus.SDK_DETECTED,
            confidence=confidence,
            provider_name=provider.name,
            sdk_name=provider.name,
            sdk_package=sdk_package,
            function_name=function_name,
            class_name=class_name,
            evidence=ev,
        )

    def sdk_package_finding(
        self,
        context: AdapterContext,
        package: str,
        *,
        line_number: int,
        usage_level: str,
        operation: str | None = None,
        confidence: float = 0.65,
        evidence: dict | None = None,
    ) -> NormalizedFinding:
        """Build generic SDK evidence for a package outside the registry."""
        ev = dict(evidence or {})
        ev["sdk_usage_level"] = usage_level
        if operation:
            ev["operation"] = operation
        ev["resolution_reason"] = (
            "External package import and client-use evidence; endpoint URL "
            "is not visible and is not inferred"
        )
        return self.make_finding(
            context,
            integration_type=IntegrationType.SDK,
            line_number=line_number,
            detection_method=DetectionMethod.SDK_ANALYSIS,
            resolution_status=ResolutionStatus.SDK_DETECTED,
            confidence=confidence,
            sdk_name=package,
            sdk_package=package,
            evidence=ev,
        )
