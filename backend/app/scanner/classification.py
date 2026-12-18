"""Endpoint classification: external operations vs internal, local and metadata.

Every finding is classified into exactly one ``ApiClassification``:

- ``THIRD_PARTY_API`` — direct outbound HTTP evidence or an invoked SDK
  operation pointing at an external service. Merely mentioning an HTTPS
  URL, importing a package, or initializing a client is not API evidence.
- ``INTERNAL_API`` — the scanned application's own backend: same-origin
  relative paths, or absolute URLs on an established first-party domain
  (explicitly configured, or evidenced in-repo via site/base-URL
  configuration variables).
- ``LOCAL_OR_DEVELOPMENT`` — localhost/loopback, private or link-local
  IPs, single-label intranet hostnames, ``.local``/``.internal`` names.
- ``CONFIGURATION_OR_DOCUMENTATION`` — schema references, documentation
  URLs and package metadata that are merely *mentioned* in config
  files, with no outbound-request evidence.
- ``UNKNOWN_EXTERNAL`` — an outbound call whose destination cannot be
  established confidently (env-var bases, placeholders, dynamic
  expressions).  Kept separate from confirmed third-party endpoints;
  never silently promoted.

Classification is evidence-based and central (orchestrator), so all
language adapters share it.  Internal/diagnostic findings are retained
in reports/history; API listings filter to ``THIRD_PARTY_API`` by
default.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable
from urllib.parse import urlparse

from app.scanner.models import (
    ApiClassification,
    IntegrationType,
    NormalizedFinding,
)
from app.scanner.redaction import redact_url
from app.scanner.url_resolution import url_origin

_INTERNAL_SUFFIXES = (".local", ".internal", ".lan", ".home", ".intranet", ".corp")

# JSON/YAML keys whose values are document metadata, never endpoints.
_METADATA_KEY_NAMES = {
    "$schema",
    "$id",
    "schema",
    "homepage",
    "repository",
    "bugs",
    "author",
    "license",
    "docs",
    "documentation",
    "documentation_url",
    "documentationurl",
    "docs_url",
    "docsurl",
    "support",
    "terms",
    "privacy",
}

# Variable names that evidence the application's own site domain.
# Deliberately excludes BASE_URL/API names: an API base URL variable
# evidences a (usually external) service base, not the app's own domain.
SITE_VARIABLE_RE = re.compile(r"(SITE|APP|PUBLIC|OWN)[_-]?(URL|DOMAIN)")


def is_internal_host(host: str | None) -> bool:
    """True when a hostname/IP can only exist inside the project's own infra."""
    if not host:
        return True
    hostname = host.strip().lower().rstrip(".")
    if not hostname or hostname == "localhost":
        return True
    if hostname.endswith(_INTERNAL_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(hostname)
    except ValueError:
        # Not an IP literal: a single-label name (no dot) can only be
        # resolved inside the project's own network/DNS.
        return "." not in hostname
    return ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved


def hostname_of(url: str | None) -> str | None:
    if not url:
        return None
    try:
        return urlparse(url).hostname
    except ValueError:
        return None


def normalize_domain(value: str) -> str | None:
    """Normalize a configured domain/URL entry to a bare hostname."""
    cleaned = value.strip().lower().rstrip(".")
    if not cleaned:
        return None
    if "://" in cleaned:
        return hostname_of(cleaned)
    # Strip any port/path the user may have included.
    cleaned = cleaned.split("/")[0].split(":")[0]
    return cleaned or None


def is_internal_url(url: str | None) -> bool:
    """True for absolute URLs pointing at internal hosts."""
    if not url:
        return False
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https", "ws", "wss"} and not url.startswith("//"):
        return False
    host = parsed.hostname
    if host is None:
        return False
    return is_internal_host(host)


def is_same_origin_template(template: str | None, url: str | None = None) -> bool:
    """True when a finding's endpoint is a same-origin relative path."""
    if url:
        return False
    if not template:
        return False
    stripped = template.strip()
    if stripped.startswith("//"):
        return is_internal_host(hostname_of(stripped))
    if "://" in stripped:
        return is_internal_url(stripped)
    return stripped.startswith(("/", "./", "../"))


def _endpoint_parts(
    finding: NormalizedFinding,
) -> tuple[str | None, str | None, str | None]:
    """(hostname, endpoint_path, base_url) derived from url/template."""
    raw = finding.url or finding.url_template
    if not raw:
        return None, None, None
    parsed = urlparse(raw)
    host = parsed.hostname
    path = parsed.path or None
    if not path and not finding.url:
        # Relative or placeholder template: path is everything before '?'.
        path = raw.split("?", 1)[0].split("#", 1)[0] or None
        if "://" in raw and host:
            # Strip scheme://host prefix if present.
            rest = raw.split("://", 1)[1]
            slash = rest.find("/")
            path = rest[slash:].split("?", 1)[0] if slash >= 0 else "/"
    base = url_origin(redact_url(finding.url)) if finding.url else None
    return host, path, base


def _is_documentation_url(
    finding: NormalizedFinding, host: str | None, path: str | None
) -> bool:
    """Schema/documentation/metadata URLs (non-request findings only)."""
    if finding.integration_type == IntegrationType.DIRECT_HTTP:
        return False  # an actual outbound request is endpoint evidence
    variable_name = str(finding.evidence.get("variable_name") or "").lower()
    key_path = str(finding.evidence.get("config_key_path") or "").lower()
    if (
        variable_name in _METADATA_KEY_NAMES
        or key_path.rsplit(".", 1)[-1] in _METADATA_KEY_NAMES
    ):
        return True
    lowered_path = (path or "").lower()
    lowered_host = (host or "").lower()
    if lowered_host.startswith(("docs.", "documentation.")):
        return True
    # Package artifacts (npm tarballs etc.) are downloads, not APIs.
    if lowered_path.endswith((".tgz", ".tar.gz", ".zip")) or "/-/" in lowered_path:
        return True
    if lowered_host == "registry.npmjs.org":
        return True
    if "schema" in lowered_path and lowered_path.rstrip("/").endswith(".json"):
        return True
    if lowered_path.endswith((".md", ".rst")) or "/docs/" in lowered_path:
        return True
    return lowered_path.endswith((".xsd", ".dtd"))


def _framework_kind(finding: NormalizedFinding) -> str | None:
    """``framework``/``utility`` when the SDK package is infra, else None."""
    from app.scanner.sdk_registry import package_kind

    return package_kind(finding.sdk_package) or package_kind(finding.sdk_name)


def classify_finding(
    finding: NormalizedFinding,
    *,
    first_party_domains: Iterable[str] = (),
) -> NormalizedFinding:
    """Return a copy of ``finding`` stamped with its classification.

    ``first_party_domains`` are bare hostnames established as the
    application's own (operator configuration and/or in-repo site-URL
    evidence collected by the orchestrator).
    """
    first_party = {
        host for value in first_party_domains if (host := normalize_domain(value))
    }
    host, path, base_url = _endpoint_parts(finding)

    classification: ApiClassification
    reason: str

    usage_level = finding.usage_level or finding.evidence.get("sdk_usage_level")
    is_sdk_operation = (
        finding.integration_type == IntegrationType.SDK
        and (usage_level == "operation" or bool(finding.evidence.get("operation")))
    )

    if host is not None and host.lower() in first_party:
        classification = ApiClassification.INTERNAL_API
        reason = f"Host {host} is an established first-party domain"
    elif host is not None and is_internal_host(host):
        classification = ApiClassification.LOCAL_OR_DEVELOPMENT
        reason = f"Host {host} is localhost/private/intranet"
    elif _is_documentation_url(finding, host, path):
        classification = ApiClassification.CONFIGURATION_OR_DOCUMENTATION
        reason = "Schema/documentation/metadata URL with no outbound-request evidence"
    elif (
        finding.integration_type == IntegrationType.SDK
        and _framework_kind(finding) is not None
    ):
        # Framework/utility package usage (router.push, cookies().set,
        # pathname.startsWith…) is application infrastructure, never a
        # third-party API — even when a method is invoked on it.
        classification = ApiClassification.CONFIGURATION_OR_DOCUMENTATION
        reason = (
            f"{_framework_kind(finding).capitalize()} package "
            f"({finding.sdk_package}) usage is not a third-party API integration"
        )
    elif is_sdk_operation:
        classification = ApiClassification.THIRD_PARTY_API
        reason = "SDK operation is invoked for an external package"
    elif finding.integration_type == IntegrationType.SDK:
        classification = ApiClassification.CONFIGURATION_OR_DOCUMENTATION
        reason = "SDK package is imported or initialized but no operation is observed"
    elif finding.integration_type == IntegrationType.DEPENDENCY:
        classification = ApiClassification.CONFIGURATION_OR_DOCUMENTATION
        reason = "Dependency metadata without an observed external operation"
    elif (
        finding.integration_type == IntegrationType.DIRECT_HTTP
        and finding.url
        and host is not None
    ):
        classification = ApiClassification.THIRD_PARTY_API
        reason = "Outbound HTTP request to an external host"
    elif (
        finding.integration_type == IntegrationType.DIRECT_HTTP
        and host is not None
        and finding.url_template
        and urlparse(finding.url_template).scheme
        in {"http", "https", "ws", "wss"}
    ):
        # Absolute template whose path/query still has unresolved
        # parameters (e.g. ``https://api.example.com/users/{id}``):
        # the external host is established even though ``url`` is None.
        classification = ApiClassification.THIRD_PARTY_API
        reason = "Outbound HTTP request to an external host (path parameters unresolved)"
    elif is_same_origin_template(finding.url_template):
        classification = ApiClassification.INTERNAL_API
        reason = "Same-origin relative path (application's own routes)"
    elif finding.integration_type == IntegrationType.DIRECT_HTTP:
        classification = ApiClassification.UNKNOWN_EXTERNAL
        reason = "Outbound request destination cannot be resolved confidently"
    elif finding.integration_type in {
        IntegrationType.CONFIGURATION,
        IntegrationType.DEPENDENCY,
    }:
        classification = ApiClassification.CONFIGURATION_OR_DOCUMENTATION
        reason = "External URL is referenced as configuration, not invoked"
    elif finding.url:
        classification = ApiClassification.UNKNOWN_EXTERNAL
        reason = "Absolute URL without a resolvable host"
    else:
        classification = ApiClassification.UNKNOWN_EXTERNAL
        reason = (
            "Outbound call with unresolved destination "
            "(dynamic/configured URL not statically established)"
        )

    return finding.model_copy(
        update={
            "api_classification": classification,
            "hostname": host,
            "endpoint_path": path,
            "base_url": base_url,
            "classification_reason": reason,
        }
    )


def classify_findings(
    findings: list[NormalizedFinding],
    *,
    first_party_domains: Iterable[str] = (),
) -> list[NormalizedFinding]:
    """Classify every finding (order preserved)."""
    domains = list(first_party_domains)
    return [classify_finding(f, first_party_domains=domains) for f in findings]


def collect_first_party_hosts(
    findings: list[NormalizedFinding],
    constants: dict[str, str] | None = None,
) -> set[str]:
    """Hosts evidenced as the application's own site domain.

    Sources: configuration findings whose variable name looks like a
    site URL (``SITE_URL``, ``APP_URL``, ``NEXT_PUBLIC_SITE_URL`` …)
    and adapter constants with such names.  Name resemblance alone
    (e.g. a domain merely containing the repo name) is *not* used.
    """
    hosts: set[str] = set()

    def _maybe(name: str, value: str | None) -> None:
        if not value or "API" in name.upper():
            return
        if not SITE_VARIABLE_RE.search(name.upper()):
            return
        host = hostname_of(value)
        if host:
            hosts.add(host.lower())

    for finding in findings:
        variable = finding.evidence.get("variable_name")
        if isinstance(variable, str):
            _maybe(variable, finding.url or finding.url_template)
    for name, value in (constants or {}).items():
        _maybe(name, value)
    return hosts


def is_external_finding(finding: NormalizedFinding) -> bool:
    """True when the finding belongs in the primary external listing.

    Confirmed third-party endpoints qualify, as do ``UNKNOWN_EXTERNAL``
    unresolved outbound calls (kept visible under their own
    classification, never promoted to confirmed).  Internal, local and
    documentation findings do not.
    """
    return finding.api_classification in {
        ApiClassification.THIRD_PARTY_API,
        ApiClassification.UNKNOWN_EXTERNAL,
    }


def partition_external(
    findings: list[NormalizedFinding],
) -> tuple[list[NormalizedFinding], int]:
    """Split findings into (externally-visible, internal-skipped count)."""
    external = [f for f in findings if is_external_finding(f)]
    return external, len(findings) - len(external)
