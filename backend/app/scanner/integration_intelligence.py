"""Evidence-based integration categories, features, importance and grouping.

Deterministic layer: turns classified ``NormalizedFinding`` values into
consolidated ``IntegrationRecord`` values grouped by evidence-backed
service identity.  It deliberately does *not* call an LLM — semantic
review of these records (which third-party APIs are worth monitoring)
lives in ``app.agent.monitoring_agent``, downstream of the scanner.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable

from app.scanner.models import (
    ApiClassification,
    ImportanceLevel,
    IntegrationCategory,
    IntegrationOperation,
    IntegrationRecord,
    IntegrationType,
    NormalizedFinding,
)
from app.scanner.sdk_registry import (
    package_kind,
    provider_for_domain,
    provider_for_evidence_text,
    provider_for_sdk_package_name,
)
from app.scanner.url_resolution import url_origin

_HTTP_CALL_RE = re.compile(
    r"(?P<client>[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*)\s*\.\s*"
    r"(?:get|post|put|patch|delete|head|options)\b(?:\s*\()?",
    re.IGNORECASE,
)
_ASSET_ELEMENT_RE = re.compile(
    r"<(?:img|picture|video|audio|source|script|iframe|track|embed)\b[^>]*\b(?:src|poster)\s*=",
    re.IGNORECASE,
)
_ASSET_LINK_RE = re.compile(r"<link\b[^>]*\b(?:href|src)\s*=", re.IGNORECASE)
_EXTERNAL_LINK_RE = re.compile(
    r"<a\b[^>]*\bhref\s*=|(?:window|document|location)\.href\s*=",
    re.IGNORECASE,
)
_SCHEMA_CONTEXT_RE = re.compile(
    r"\$schema|@context|itemtype|xmlns(?::[\w.-]+)?\s*=|json.?schema",
    re.IGNORECASE,
)
_ASSET_EXTENSION_RE = re.compile(
    r"\.(?:avif|bmp|css|eot|gif|ico|jpe?g|js|mp[34]|ogg|otf|pdf|png|svg|"
    r"tiff?|ttf|webm|webp|woff2?)(?:[?#]|$)",
    re.IGNORECASE,
)

_IMPORTANCE_ORDER = (
    ImportanceLevel.CRITICAL,
    ImportanceLevel.HIGH,
    ImportanceLevel.MEDIUM,
    ImportanceLevel.LOW,
    ImportanceLevel.INFORMATIONAL,
    ImportanceLevel.UNKNOWN,
)


def _usage_level(finding: NormalizedFinding) -> str:
    """Usable usage level: explicit field, evidence, or derived."""
    if finding.usage_level:
        return finding.usage_level
    explicit = finding.evidence.get("sdk_usage_level")
    if isinstance(explicit, str) and explicit:
        return explicit
    if finding.integration_type == IntegrationType.SDK:
        return "operation" if finding.evidence.get("operation") else "unknown"
    if finding.integration_type == IntegrationType.DEPENDENCY:
        return "dependency"
    if finding.integration_type == IntegrationType.DIRECT_HTTP:
        return "operation"
    if finding.integration_type == IntegrationType.CONFIGURATION:
        return "configuration"
    return "unknown"


def _is_sdk_operation(finding: NormalizedFinding) -> bool:
    return bool(
        finding.evidence.get("operation")
        or _usage_level(finding) == "operation"
    ) and finding.integration_type == IntegrationType.SDK


def _context_text(finding: NormalizedFinding) -> str:
    parts = [
        str(finding.evidence.get("pattern") or ""),
        str(finding.evidence.get("context") or ""),
        str(finding.evidence.get("config_key_path") or ""),
        str(finding.evidence.get("variable_name") or ""),
        finding.original_expression or "",
    ]
    return " ".join(parts)


# Hosts whose http(s) references are served media assets, not APIs.
_ASSET_HOSTS = frozenset(
    {
        "images.unsplash.com",
        "unsplash.com",
        "images.pexels.com",
        "upload.wikimedia.org",
        "commons.wikimedia.org",
        "i.imgur.com",
        "imgur.com",
        "res.cloudinary.com",
        "images.ctfassets.net",
        "cdn.pixabay.com",
        "images.pixabay.com",
    }
)
# Hosts/paths that are human navigation targets (invites, chats, socials).
_LINK_HOSTS = frozenset(
    {
        "chat.whatsapp.com",
        "wa.me",
        "api.whatsapp.com",
        "t.me",
        "telegram.me",
        "discord.gg",
        "discord.com",
        "twitter.com",
        "x.com",
        "facebook.com",
        "instagram.com",
        "linkedin.com",
        "youtube.com",
        "github.com",
    }
)


def _url_host_and_path(finding: NormalizedFinding) -> tuple[str | None, str]:
    raw = finding.url or finding.url_template or ""
    from urllib.parse import urlparse

    try:
        parsed = urlparse(raw)
    except ValueError:
        return finding.hostname, raw
    return (parsed.hostname or finding.hostname), (parsed.path or "")


def _reference_category(finding: NormalizedFinding) -> IntegrationCategory | None:
    """Classify asset/link/schema references from context (non-API findings)."""
    text = _context_text(finding)
    if _SCHEMA_CONTEXT_RE.search(text):
        return IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION
    if _ASSET_ELEMENT_RE.search(text) or _ASSET_LINK_RE.search(text):
        return IntegrationCategory.EXTERNAL_ASSET
    if re.search(r"\burl\s*\(", text, re.IGNORECASE):
        return IntegrationCategory.EXTERNAL_ASSET
    host, path = _url_host_and_path(finding)
    # Media served from a data file still carries its extension in the
    # path (query strings like ?width=1400 must not hide it).
    if _ASSET_EXTENSION_RE.search(path):
        return IntegrationCategory.EXTERNAL_ASSET
    if host and host.lower() in _ASSET_HOSTS:
        return IntegrationCategory.EXTERNAL_ASSET
    if _EXTERNAL_LINK_RE.search(text) or re.search(
        r"\bhref\s*[:=]", text, re.IGNORECASE
    ):
        return IntegrationCategory.EXTERNAL_LINK
    variable = str(finding.evidence.get("variable_name") or "").upper()
    if host and host.lower() in _LINK_HOSTS:
        return IntegrationCategory.EXTERNAL_LINK
    if any(
        marker in variable
        for marker in ("INVITE", "WHATSAPP", "_CHAT", "SOCIAL", "_LINK")
    ):
        return IntegrationCategory.EXTERNAL_LINK
    if "/invite/" in path.lower():
        return IntegrationCategory.EXTERNAL_LINK
    if _ASSET_EXTENSION_RE.search(finding.url or finding.url_template or ""):
        return IntegrationCategory.EXTERNAL_ASSET
    return None


def _features_for_finding(finding: NormalizedFinding) -> list[str]:
    operation = str(finding.evidence.get("operation") or "")
    text = " ".join(
        (
            operation,
            _context_text(finding),
            finding.endpoint_path or "",
            finding.function_name or "",
            finding.class_name or "",
        )
    ).lower()
    features: set[str] = set()
    if re.search(r"\b(auth|authentication|sign.?in|sign.?up|sign.?out|login)\b", text):
        features.add("authentication")
    if re.search(r"\b(payment|checkout|subscription|invoice|charge|refund)\b", text):
        features.add("payments")
    if re.search(r"\b(emails?|mails?|deliver)\b", text) and re.search(
        r"\b(send|create|deliver|emails?|mails?)\b", text
    ):
        features.add("email")
    if re.search(r"\b(storage|bucket|upload|download)\b", text):
        features.add("storage")
    if re.search(
        r"\.from\s*\([^)]*\)\s*\.\s*(select|insert|update|delete|upsert)\b"
        r"|\b(database|db|query|sql)\b",
        text,
    ):
        features.add("database")
    if re.search(r"\b(image|video|media|asset)\b", text):
        features.add("media")
    return sorted(features)


def _importance(
    category: IntegrationCategory,
    features: set[str],
    findings: Iterable[NormalizedFinding],
) -> ImportanceLevel:
    """Usage importance — independent of detection confidence."""
    if category == IntegrationCategory.EXTERNAL_ASSET:
        return ImportanceLevel.LOW
    if category in {
        IntegrationCategory.EXTERNAL_LINK,
        IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION,
    }:
        return ImportanceLevel.INFORMATIONAL
    if category not in {
        IntegrationCategory.API_INTEGRATION,
        IntegrationCategory.UNKNOWN_EXTERNAL,
    }:
        return ImportanceLevel.UNKNOWN
    if category == IntegrationCategory.UNKNOWN_EXTERNAL or not features:
        return ImportanceLevel.UNKNOWN

    findings = list(findings)
    evidence = " ".join(_context_text(f) for f in findings).lower()
    if re.search(r"\bcritical_dependency\b|\bfail.?closed\b|\bmandatory\b", evidence):
        return ImportanceLevel.CRITICAL
    if features.intersection({"authentication", "payments"}) and any(
        re.search(
            r"\b(login|sign.?in|checkout|process.?payment|create.?payment)\b",
            " ".join(
                (
                    f.function_name or "",
                    f.endpoint_path or "",
                    str(f.evidence.get("operation") or ""),
                )
            ),
            re.IGNORECASE,
        )
        for f in findings
    ):
        return ImportanceLevel.HIGH
    return ImportanceLevel.MEDIUM


def _receiver(finding: NormalizedFinding) -> str | None:
    pattern = str(finding.evidence.get("pattern") or "")
    match = _HTTP_CALL_RE.search(pattern)
    return match.group("client") if match else None


def _provider_id_for_finding(finding: NormalizedFinding) -> str | None:
    """Registry provider id evidenced by this finding, if any.

    Sources of proof, in order: the finding's own ``provider_id``
    (set during enrichment on a previous pass), its URL domain, its
    SDK package, and provider-named env/config variables in dynamic
    URL templates (``${NEXT_PUBLIC_SUPABASE_URL}/rest/v1/…``).  The
    last form is what correlates a direct-HTTP call whose base URL is
    configured via a provider-named variable with that provider's SDK
    evidence — without inventing a hostname.
    """
    if finding.provider_id:
        return finding.provider_id
    evidence_provider = finding.evidence.get("provider_id")
    if isinstance(evidence_provider, str) and evidence_provider:
        return evidence_provider
    if finding.provider_name:
        from app.scanner.sdk_registry import PROVIDERS

        wanted = finding.provider_name.strip().lower()
        for candidate in PROVIDERS:
            if candidate.name.lower() == wanted or candidate.provider_id == wanted:
                return candidate.provider_id
    provider = provider_for_domain(finding.url or finding.url_template)
    if provider is not None:
        return provider.provider_id
    provider = provider_for_sdk_package_name(
        finding.sdk_package or finding.sdk_name or ""
    )
    if provider is not None:
        return provider.provider_id
    tokens: list[str] = []
    variable = finding.evidence.get("variable_name")
    if isinstance(variable, str):
        tokens.append(variable)
    for text in (finding.url_template, finding.url, finding.original_expression):
        if text:
            tokens.extend(re.findall(r"[A-Z][A-Z0-9_]{2,}", text))
    for token in tokens:
        provider = provider_for_evidence_text(token.upper())
        if provider is not None:
            return provider.provider_id
    return None


def _provider_slug(finding: NormalizedFinding) -> str | None:
    """Slugified provider name for display grouping when no registry id."""
    name = (finding.provider_name or "").strip().lower()
    if not name:
        return None
    slug = re.sub(r"[^a-z0-9]+", "-", name).strip("-")
    return slug or None


def _integration_key(finding: NormalizedFinding, category: IntegrationCategory) -> str:
    # Canonical service identity: a registry-resolved provider id is
    # shared by SDK and direct-HTTP evidence, so both consolidate into
    # ONE integration.  Uncertain relationships (no registry proof)
    # stay separate under sdk:/finding: keys.
    provider_id = finding.provider_id or _provider_id_for_finding(finding)
    if category in {
        IntegrationCategory.FRAMEWORK,
        IntegrationCategory.UTILITY_LIBRARY,
    }:
        package = (finding.sdk_package or finding.sdk_name or "").lower()
        return f"sdk:{package}"
    if provider_id:
        return f"provider:{provider_id}"
    if category == IntegrationCategory.API_INTEGRATION and finding.hostname:
        # Same established host = same service, regardless of which
        # HTTP client/receiver or file produced the evidence.
        return f"host:{finding.hostname.lower()}"
    if finding.sdk_package or finding.sdk_name:
        package = (finding.sdk_package or finding.sdk_name or "").lower()
        provider = (finding.provider_name or "").lower()
        return f"sdk:{provider or package}"
    if finding.provider_name:
        return f"provider:{_provider_slug(finding) or finding.provider_name.lower()}"
    client = finding.evidence.get("cross_file_http_client")
    if isinstance(client, dict):
        definition = str(client.get("definition_file") or "")
        symbol = str(client.get("definition_symbol") or "")
        return f"http-client:{definition}:{symbol}:{finding.hostname or 'unresolved'}"
    if category == IntegrationCategory.EXTERNAL_ASSET and finding.hostname:
        return f"asset:{finding.hostname.lower()}"
    if category == IntegrationCategory.EXTERNAL_LINK and finding.hostname:
        return f"link:{finding.hostname.lower()}"
    if category == IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION:
        return f"reference:{finding.url or finding.url_template or finding.finding_id}"
    receiver = _receiver(finding)
    if (
        category == IntegrationCategory.API_INTEGRATION
        and receiver
        and finding.hostname
    ):
        return (
            f"http-client:{finding.source_file}:{receiver.lower()}:"
            f"{finding.hostname.lower()}"
        )
    return f"finding:{finding.finding_id}"


def monitoring_eligibility_for(
    category: IntegrationCategory,
    *,
    hostname: str | None,
    base_url: str | None,
    provider_id: str | None,
    has_sdk: bool,
) -> str:
    """Whether an integration can be watched, and what is missing.

    - ``READY_TO_MONITOR``: a hostname/base URL is established by
      evidence.  An SDK method (or a known provider id) alone never
      qualifies — the host must actually be resolved.
    - ``NEEDS_CONTRACT_DISCOVERY``: service identity is established
      (known provider) but no host/usable contract from evidence yet.
    - ``NEEDS_HOST_RESOLUTION``: an operation is invoked but the
      service host cannot be established.
    - ``NEEDS_USER_REVIEW``: evidence is ambiguous.
    - ``EXCLUDED``: not an API integration at all (framework, utility,
      asset, link, configuration/documentation, internal/local).
    """
    if category == IntegrationCategory.API_INTEGRATION:
        if hostname or base_url:
            return "READY_TO_MONITOR"
        if provider_id:
            return "NEEDS_CONTRACT_DISCOVERY"
        if has_sdk:
            return "NEEDS_HOST_RESOLUTION"
        return "NEEDS_USER_REVIEW"
    if category == IntegrationCategory.EXTERNAL_SDK:
        if hostname or base_url:
            return "NEEDS_CONTRACT_DISCOVERY"
        if provider_id:
            return "NEEDS_CONTRACT_DISCOVERY"
        return "NEEDS_HOST_RESOLUTION"
    if category == IntegrationCategory.UNKNOWN_EXTERNAL:
        return "NEEDS_USER_REVIEW"
    return "EXCLUDED"


def enrich_integration_findings(
    findings: list[NormalizedFinding],
) -> list[NormalizedFinding]:
    """Assign evidence-backed categories, use levels, features and group keys.

    Category precedence (first match wins): internal/local ->
    framework/utility package -> dependency-only / SDK-without-operation
    -> confirmed API operation -> reference category (asset/link/schema)
    -> unknown.  A package dependency or SDK import alone never becomes
    a confirmed API integration.
    """
    enriched: list[NormalizedFinding] = []
    for finding in findings:
        api_class = finding.api_classification
        provider_id = _provider_id_for_finding(finding)
        # Carry the resolved provider id on a copy so grouping and
        # record building see the same identity.
        finding = finding.model_copy(update={"provider_id": provider_id})
        kind = package_kind(finding.sdk_package) or package_kind(finding.sdk_name)

        if api_class == ApiClassification.INTERNAL_API:
            category = IntegrationCategory.INTERNAL_API
        elif api_class == ApiClassification.LOCAL_OR_DEVELOPMENT:
            category = IntegrationCategory.LOCAL_OR_DEVELOPMENT
        elif kind == "framework":
            category = IntegrationCategory.FRAMEWORK
        elif kind == "utility":
            category = IntegrationCategory.UTILITY_LIBRARY
        elif finding.integration_type == IntegrationType.DEPENDENCY:
            # Declared in a manifest only: evidence of a package, not
            # of active usage.  Merges into the provider's record when
            # operations exist under the same key.
            category = IntegrationCategory.EXTERNAL_SDK
        elif finding.integration_type == IntegrationType.SDK and not _is_sdk_operation(
            finding
        ):
            # Imported/initialized but no operation observed.
            category = IntegrationCategory.EXTERNAL_SDK
        else:
            category = (
                None
                if finding.integration_type
                in {IntegrationType.DIRECT_HTTP, IntegrationType.SDK}
                else _reference_category(finding)
            )
            if category is None:
                if (
                    finding.integration_type == IntegrationType.SDK
                    and _is_sdk_operation(finding)
                    and api_class == ApiClassification.THIRD_PARTY_API
                ) or (
                    finding.integration_type == IntegrationType.DIRECT_HTTP
                    and api_class == ApiClassification.THIRD_PARTY_API
                ):
                    category = IntegrationCategory.API_INTEGRATION
                elif api_class == ApiClassification.UNKNOWN_EXTERNAL:
                    category = IntegrationCategory.UNKNOWN_EXTERNAL
                else:
                    category = IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION

        features: list[str] = []
        if category == IntegrationCategory.API_INTEGRATION:
            features = _features_for_finding(finding)

        enriched.append(
            finding.model_copy(
                update={
                    "integration_category": category,
                    "integration_key": _integration_key(finding, category),
                    "usage_level": _usage_level(finding),
                    "application_features": features,
                    "importance": _importance(category, set(features), [finding]),
                }
            )
        )
    return enriched


def _provider_id_for(entries: list[NormalizedFinding]) -> str | None:
    for entry in entries:
        provider_id = _provider_id_for_finding(entry)
        if provider_id:
            return provider_id
    return None


def build_integration_records(
    findings: list[NormalizedFinding],
) -> list[IntegrationRecord]:
    """Group findings into service records without merging by HTTP library alone."""
    grouped: dict[str, list[NormalizedFinding]] = {}
    for finding in findings:
        category = finding.integration_category
        if category in {
            IntegrationCategory.INTERNAL_API,
            IntegrationCategory.LOCAL_OR_DEVELOPMENT,
            None,
        }:
            continue
        key = finding.integration_key or f"finding:{finding.finding_id}"
        grouped.setdefault(key, []).append(finding)

    records: list[IntegrationRecord] = []
    for key, entries in grouped.items():
        categories = {entry.integration_category for entry in entries}
        # A merged SDK+HTTP group is a confirmed API integration; an
        # operation-less SDK group stays EXTERNAL_SDK.  Otherwise the
        # first category wins (groups are single-category in practice).
        if IntegrationCategory.API_INTEGRATION in categories:
            category = IntegrationCategory.API_INTEGRATION
        elif IntegrationCategory.EXTERNAL_SDK in categories:
            category = IntegrationCategory.EXTERNAL_SDK
        else:
            category = next(iter(categories))
        service_name = next(
            (
                entry.provider_name or entry.sdk_name or entry.sdk_package
                for entry in entries
                if entry.provider_name or entry.sdk_name or entry.sdk_package
            ),
            None,
        )
        if service_name is None:
            service_name = {
                IntegrationCategory.EXTERNAL_ASSET: "External asset provider",
                IntegrationCategory.EXTERNAL_LINK: "External link",
                IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION: "External reference",
                IntegrationCategory.UNKNOWN_EXTERNAL: "Unknown external service",
                IntegrationCategory.API_INTEGRATION: "Unknown external service",
            }.get(category, "Unknown external service")

        hostname = next(
            (entry.hostname for entry in entries if entry.hostname), None
        )
        base_url = next((entry.base_url for entry in entries if entry.base_url), None)
        if base_url is None:
            for entry in entries:
                if entry.url:
                    base_url = url_origin(entry.url)
                    if base_url:
                        break
        provider_id = _provider_id_for(entries)

        features = sorted(
            {feature for entry in entries for feature in entry.application_features}
        )
        if category == IntegrationCategory.API_INTEGRATION and not features:
            features = ["unknown"]

        operation_entries = [
            entry
            for entry in entries
            if (
                entry.integration_category == IntegrationCategory.API_INTEGRATION
                and (
                    entry.integration_type == IntegrationType.DIRECT_HTTP
                    or entry.usage_level == "operation"
                    or bool(entry.evidence.get("operation"))
                )
            )
            or (
                entry.integration_category != IntegrationCategory.API_INTEGRATION
                and (entry.url or entry.url_template)
            )
        ]
        operations = [
            IntegrationOperation(
                finding_id=str(getattr(entry, "id", None) or entry.finding_id),
                integration_type=entry.integration_type.value,
                operation=(
                    str(entry.evidence.get("operation"))
                    if entry.evidence.get("operation")
                    else f"HTTP {entry.http_method}"
                    if entry.http_method
                    else "asset reference"
                    if entry.integration_category == IntegrationCategory.EXTERNAL_ASSET
                    else "external link"
                    if entry.integration_category == IntegrationCategory.EXTERNAL_LINK
                    else "external reference"
                ),
                http_method=entry.http_method,
                endpoint=entry.url or entry.url_template,
                source_file=entry.source_file,
                line_number=entry.line_number,
                confidence=entry.confidence,
                evidence={
                    "pattern": entry.evidence.get("pattern"),
                    "resolution_reason": entry.evidence.get("resolution_reason"),
                },
            )
            for entry in operation_entries
        ]

        importance_values = [
            entry.importance
            for entry in entries
            if entry.integration_category == category
        ]
        importance = next(
            (
                level
                for level in _IMPORTANCE_ORDER
                if level in importance_values
            ),
            ImportanceLevel.UNKNOWN,
        )
        active_entries = operation_entries or entries
        records.append(
            IntegrationRecord(
                integration_key=key,
                service_name=service_name,
                hostname=hostname,
                base_url=base_url,
                provider_id=provider_id,
                monitoring_eligibility=monitoring_eligibility_for(
                    category,
                    hostname=hostname,
                    base_url=base_url,
                    provider_id=provider_id,
                    has_sdk=any(entry.sdk_package for entry in entries),
                ),
                category=category,
                sdk_name=next(
                    (
                        entry.sdk_name or entry.sdk_package
                        for entry in entries
                        if entry.sdk_name or entry.sdk_package
                    ),
                    None,
                ),
                http_client=next(
                    (
                        entry.http_client_library
                        for entry in entries
                        if entry.http_client_library
                    ),
                    None,
                ),
                operations=operations,
                application_features=features,
                source_files=sorted({entry.source_file for entry in entries}),
                importance=importance,
                confidence=min(entry.confidence for entry in active_entries),
                evidence=[
                    {
                        "source_file": entry.source_file,
                        "line_number": entry.line_number,
                        "pattern": entry.evidence.get("pattern"),
                        "usage_level": entry.usage_level,
                    }
                    for entry in entries
                ],
                unresolved_items=sorted(
                    {
                        f"{entry.source_file}:{entry.line_number}"
                        for entry in entries
                        if entry.api_classification
                        == ApiClassification.UNKNOWN_EXTERNAL
                        or entry.resolution_status.value == "unresolved"
                    }
                ),
            )
        )
    return sorted(
        records,
        key=lambda record: (
            record.category.value,
            record.service_name.lower() if record.service_name else "",
            record.integration_key,
        ),
    )


def integration_summary_counts(
    findings: list[NormalizedFinding], records: list[IntegrationRecord]
) -> dict[str, int | dict[str, int]]:
    """Headline counters for a scan (confirmed APIs, assets, unknowns…)."""
    category_counts = Counter(
        (
            finding.integration_category.value
            if finding.integration_category
            else IntegrationCategory.UNKNOWN_EXTERNAL.value
        )
        for finding in findings
    )
    unused_keys = {
        finding.integration_key
        for finding in findings
        if finding.integration_type == IntegrationType.DEPENDENCY
        and finding.integration_key
        and not any(
            operation.integration_type == IntegrationType.SDK
            for record in records
            if record.integration_key == finding.integration_key
            for operation in record.operations
        )
    }
    api_records = [
        record
        for record in records
        if record.category == IntegrationCategory.API_INTEGRATION
    ]
    # Distinct operation identity across confirmed API records: the
    # same operation invoked in five files is ONE unique operation
    # backed by five evidence rows.
    unique_operations = {
        (
            (op.operation or "").strip().lower(),
            (op.http_method or "").upper(),
            (op.endpoint or "").strip().lower(),
        )
        for record in api_records
        for op in record.operations
    }
    return {
        "integration_category_counts": dict(category_counts),
        # --- Unique, deduplicated entities (records, not evidence rows) ---
        "confirmed_api_integrations": len(api_records),
        "unique_confirmed_api_integrations": len(api_records),
        "sdk_integrations_used": sum(
            any(op.integration_type == IntegrationType.SDK for op in record.operations)
            for record in api_records
        ),
        "active_sdk_integrations": sum(
            any(op.integration_type == IntegrationType.SDK for op in record.operations)
            for record in api_records
        ),
        "direct_http_integrations": sum(
            any(
                op.integration_type == IntegrationType.DIRECT_HTTP
                for op in record.operations
            )
            for record in api_records
        ),
        "sdk_dependency_only_integrations": sum(
            record.category == IntegrationCategory.EXTERNAL_SDK
            and not record.operations
            for record in records
        ),
        "unique_api_operations": len(unique_operations),
        "monitorable_integrations": sum(
            record.monitoring_eligibility == "READY_TO_MONITOR" for record in records
        ),
        # --- Evidence-row level counts (diagnostics, not integrations) ---
        "raw_evidence_records": len(findings),
        "external_asset_providers": sum(
            record.category == IntegrationCategory.EXTERNAL_ASSET for record in records
        ),
        "external_links": sum(
            record.category == IntegrationCategory.EXTERNAL_LINK for record in records
        ),
        "unknown_external_findings": sum(
            finding.integration_category == IntegrationCategory.UNKNOWN_EXTERNAL
            for finding in findings
        ),
        "excluded_findings": sum(
            finding.integration_category
            in {
                IntegrationCategory.FRAMEWORK,
                IntegrationCategory.UTILITY_LIBRARY,
                IntegrationCategory.EXTERNAL_ASSET,
                IntegrationCategory.EXTERNAL_LINK,
                IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION,
                IntegrationCategory.INTERNAL_API,
                IntegrationCategory.LOCAL_OR_DEVELOPMENT,
            }
            for finding in findings
        ),
        "unresolved_host_findings": sum(
            finding.resolution_status.value == "unresolved"
            or finding.integration_category == IntegrationCategory.UNKNOWN_EXTERNAL
            for finding in findings
        ),
        "framework_utility_dependencies": sum(
            record.category
            in {
                IntegrationCategory.FRAMEWORK,
                IntegrationCategory.UTILITY_LIBRARY,
            }
            for record in records
        ),
        "unused_sdk_dependencies": len(unused_keys),
        "critical_high_integrations": sum(
            record.category == IntegrationCategory.API_INTEGRATION
            and record.importance in {ImportanceLevel.CRITICAL, ImportanceLevel.HIGH}
            for record in records
        ),
    }
