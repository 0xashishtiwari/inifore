"""Repository scanner orchestrator.

Coordinates safe traversal, language detection, adapter dispatch,
configuration/dependency analysis, deduplication, and report counts.
Contains no language-specific parsing logic of its own.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from app.core.logging import get_logger
from app.scanner.adapters import AdapterRegistry
from app.scanner.adapters.base import AdapterContext
from app.scanner.classification import (
    classify_findings,
    collect_first_party_hosts,
)
from app.scanner.config_analyzer import ENV_TEMPLATE_NAMES, analyze_config_file
from app.scanner.dependency_analyzer import analyze_dependencies, parse_package_json
from app.scanner.file_traversal import (
    DiscoveredFiles,
    ScanLimitExceeded,
    ScannerConfig,
    discover_files,
    read_source_text,
    validate_workspace,
)
from app.scanner.integration_intelligence import (
    build_integration_records,
    enrich_integration_findings,
    integration_summary_counts,
)
from app.scanner.language_detector import (
    LanguageDetector,
    language_counts_with_manifests,
)
from app.scanner.models import (
    DetectionMethod,
    IntegrationCategory,
    IntegrationType,
    NormalizedFinding,
    ResolutionStatus,
    ScanReport,
)
from app.scanner.redaction import redact_text, redact_url
from app.scanner.url_resolution import is_absolute_http_url, join_base_and_path

_PLACEHOLDER_RE = re.compile(r"\$\{([^}]+)\}|\{([^{}]+)\}")


def _apply_global_constants(
    findings: list[NormalizedFinding],
    constants: dict[str, str],
    constant_scopes: dict[str, dict[str, str]] | None = None,
) -> list[NormalizedFinding]:
    """Substitute cross-file constant placeholders in URL templates.

    Conservative: only values that are absolute http(s)/ws(s) URLs,
    env templates (``${VAR}``), or root-relative paths substitute;
    names match exactly or by trailing dotted segment.  Locations,
    original expressions and remaining placeholders are preserved.
    """
    if not constants and not constant_scopes:
        return findings
    # Trailing-segment matches only when unambiguous across files.
    tail_values: dict[str, set[str]] = {}
    for key, value in constants.items():
        tail_values.setdefault(key.rsplit(".", 1)[-1], set()).add(value)
    out: list[NormalizedFinding] = []
    for finding in findings:
        if finding.url is not None or not finding.url_template:
            out.append(finding)
            continue
        used: dict[str, str] = {}
        scoped = (constant_scopes or {}).get(finding.source_file, {})

        def repl(match: re.Match, scoped=scoped, used=used) -> str:
            name = (match.group(1) or match.group(2) or "").strip()
            tail = name.rsplit(".", 1)[-1]
            # Bare generic names ({url}, {path}, {host}) collide across
            # unrelated files/languages; only specifically named
            # variables (API_BASE_URL, github_api_base_url, ...) or
            # exact dotted names defined in-repo may substitute.
            if "." not in name and (
                tail.lower() in {"url", "uri", "path", "host", "endpoint", "base", "id", "key"}
                or len(tail) < 4
            ):
                return match.group(0)
            value = scoped.get(name)
            if value is None:
                value = constants.get(name)
            if value is None:
                candidates = tail_values.get(name.rsplit(".", 1)[-1], set())
                if len(candidates) == 1:
                    value = next(iter(candidates))
            if value is None or not value.startswith(
                ("http://", "https://", "ws://", "wss://", "/", "${")
            ):
                return match.group(0)
            value = redact_url(redact_text(value)) or value
            used[name] = value
            return value

        new_template = _PLACEHOLDER_RE.sub(repl, finding.url_template)
        if not used or new_template == finding.url_template:
            out.append(finding)
            continue
        evidence = dict(finding.evidence)
        evidence["cross_file_constants"] = {
            k: redact_text(v) for k, v in used.items()
        }
        updates: dict = {
            "url_template": new_template,
            "evidence": evidence,
        }
        remaining = _PLACEHOLDER_RE.search(new_template)
        parsed_host = urlparse(new_template).hostname if "://" in new_template else None
        if not remaining and is_absolute_http_url(new_template):
            updates["url"] = new_template
            updates["resolution_status"] = ResolutionStatus.CONFIRMED
            updates["confidence"] = max(finding.confidence, 0.88)
        elif parsed_host:
            updates["resolution_status"] = ResolutionStatus.INFERRED
            updates["confidence"] = max(finding.confidence, 0.7)
        elif new_template.startswith("/"):
            updates["resolution_status"] = ResolutionStatus.INFERRED
            updates["confidence"] = max(finding.confidence, 0.65)
        if finding.provider_name is None and updates.get("url"):
            from app.scanner.sdk_registry import provider_for_domain

            provider = provider_for_domain(updates["url"])
            if provider is not None:
                updates["provider_name"] = provider.name
        out.append(finding.model_copy(update=updates))
    return out


def _resolve_imported_module(
    importer: str, module: str, known_files: set[str]
) -> str | None:
    """Resolve a bounded relative or root-relative source import."""
    importer_path = Path(importer)
    if module.startswith("."):
        level = len(module) - len(module.lstrip("."))
        parts = [part for part in module[level:].replace("\\", "/").split("/") if part]
        parent = importer_path.parent
        for _ in range(max(level - 1, 0)):
            parent = parent.parent
        base = parent.joinpath(*parts).as_posix()
    else:
        base = module.replace(".", "/").replace("\\", "/").strip("/")
    candidates = [base]
    candidates.extend(
        base + suffix
        for suffix in (
            ".py",
            ".js",
            ".jsx",
            ".ts",
            ".tsx",
            ".mjs",
            ".cjs",
            ".mts",
            ".cts",
        )
    )
    candidates.extend(
        base + "/index" + suffix
        for suffix in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs")
    )
    candidates.append(base + "/__init__.py")
    return next((candidate for candidate in candidates if candidate in known_files), None)


def _build_constant_scopes(
    constants_by_file: dict[str, dict[str, str]],
    imports_by_file: dict[str, dict[str, dict[str, str]]],
    exports_by_file: dict[str, set[str]],
    languages_by_file: dict[str, str],
) -> tuple[dict[str, str], dict[str, dict[str, str]]]:
    """Build import-scoped constants and an unambiguous project fallback."""
    candidates: dict[str, set[str]] = {}
    for values in constants_by_file.values():
        for name, value in values.items():
            candidates.setdefault(name, set()).add(value)
            candidates.setdefault(name.rsplit(".", 1)[-1], set()).add(value)
    global_constants = {
        name: next(iter(values))
        for name, values in candidates.items()
        if len(values) == 1
    }

    known_files = set(constants_by_file) | set(imports_by_file)
    scopes = {
        source_file: dict(values) for source_file, values in constants_by_file.items()
    }
    for importer, imports in imports_by_file.items():
        for local_name, binding in imports.items():
            definition = _resolve_imported_module(
                importer, binding.get("module", ""), known_files
            )
            if definition is None:
                continue
            imported_name = binding.get("name", "")
            if (
                languages_by_file.get(definition) in {"javascript", "typescript"}
                and imported_name != "*"
                and imported_name not in exports_by_file.get(definition, set())
            ):
                continue
            source_constants = constants_by_file.get(definition, {})
            if imported_name == "*":
                for name, value in source_constants.items():
                    scopes.setdefault(importer, {})[f"{local_name}.{name}"] = value
                continue
            value = source_constants.get(imported_name)
            if value is not None:
                scopes.setdefault(importer, {})[local_name] = value
    return global_constants, scopes


def _link_imported_http_clients(
    findings: list[NormalizedFinding],
    *,
    instances_by_file: dict[str, dict[str, dict]],
    imports_by_file: dict[str, dict[str, dict[str, str]]],
    source_texts: dict[str, str],
    languages_by_file: dict[str, str],
    constants: dict[str, str],
    constant_scopes: dict[str, dict[str, str]],
) -> list[NormalizedFinding]:
    """Resolve calls on imported HTTP clients with explicit instance evidence."""
    known_files = set(instances_by_file) | set(imports_by_file)
    linked_instances: dict[str, dict[str, tuple[str, dict]]] = {}
    for importer, imports in imports_by_file.items():
        for local_name, binding in imports.items():
            definition = _resolve_imported_module(
                importer, binding.get("module", ""), known_files
            )
            if definition is None:
                continue
            imported_name = binding.get("name", "default")
            if imported_name == "*":
                for symbol, instance in instances_by_file.get(definition, {}).items():
                    if instance.get("exported") is False:
                        continue
                    linked_instances.setdefault(importer, {})[
                        f"{local_name}.{symbol}"
                    ] = (definition, instance)
                continue
            instance = instances_by_file.get(definition, {}).get(imported_name)
            if instance is None:
                continue
            if instance.get("exported") is False:
                continue
            linked_instances.setdefault(importer, {})[local_name] = (
                definition,
                instance,
            )

    updated: list[NormalizedFinding] = []
    for finding in findings:
        targets = linked_instances.get(finding.source_file, {})
        if (
            not targets
            or finding.integration_type != IntegrationType.DIRECT_HTTP
            or not finding.url_template
            or is_absolute_http_url(finding.url_template)
        ):
            updated.append(finding)
            continue
        pattern = str(finding.evidence.get("pattern") or "")
        matched: tuple[str, str, dict] | None = None
        for alias, (definition, instance) in targets.items():
            call = re.search(
                rf"(?<![\w$]){re.escape(alias)}\s*\.\s*"
                r"(?P<method>get|post|put|patch|delete|head|options)\s*\(",
                pattern,
                re.IGNORECASE,
            )
            if call and call.group("method").upper() == (finding.http_method or ""):
                matched = (alias, definition, instance)
                break
        if matched is None:
            updated.append(finding)
            continue

        alias, definition, instance = matched
        base = instance.get("base_url")
        if isinstance(base, str):
            # Reuse the same conservative global constant rules for a
            # client base as for request URL templates.
            base_finding = finding.model_copy(
                update={
                    "url": None,
                    "url_template": base,
                    "original_expression": base,
                    "source_file": definition,
                }
            )
            base = _apply_global_constants(
                [base_finding], constants, constant_scopes
            )[0].url_template
        combined = join_base_and_path(
            base if isinstance(base, str) else None, finding.url_template
        )
        evidence = dict(finding.evidence)
        evidence["cross_file_http_client"] = {
            "definition_file": definition,
            "definition_symbol": alias,
            "definition_line": instance.get("line_number"),
            "http_client_library": instance.get("library"),
            "base_url": base,
        }
        updates: dict = {
            "http_client_library": instance.get("library") or finding.http_client_library,
            "url_template": combined,
            "detection_method": DetectionMethod.DATA_FLOW,
            "evidence": evidence,
        }
        if combined and is_absolute_http_url(combined) and not _PLACEHOLDER_RE.search(combined):
            updates.update(
                {
                    "url": combined,
                    "resolution_status": ResolutionStatus.CONFIRMED,
                    "confidence": max(finding.confidence, 0.88),
                }
            )
        elif combined and "://" in combined:
            updates.update(
                {
                    "url": None,
                    "resolution_status": ResolutionStatus.INFERRED,
                    "confidence": max(finding.confidence, 0.7),
                }
            )
        updated.append(finding.model_copy(update=updates))

    existing_calls = {
        (finding.source_file, finding.line_number, finding.http_method)
        for finding in updated
        if finding.integration_type == IntegrationType.DIRECT_HTTP
    }
    for importer, targets in linked_instances.items():
        for line_no, line in enumerate(source_texts.get(importer, "").splitlines(), 1):
            for alias, (definition, instance) in targets.items():
                match = re.search(
                    rf"(?<![\w$]){re.escape(alias)}\s*\.\s*"
                    r"(?P<method>get|post|put|patch|delete|head|options)\s*\(",
                    line,
                    re.IGNORECASE,
                )
                if match is None:
                    continue
                method = match.group("method").upper()
                if (importer, line_no, method) in existing_calls:
                    continue
                args = _call_arguments(line, line.find("(", match.start()))
                if not args:
                    continue
                arg_expression = args[0]
                arg_value = arg_expression
                if (
                    len(arg_value) >= 2
                    and arg_value[0] in "\"'`"
                    and arg_value[-1] == arg_value[0]
                ):
                    arg_value = arg_value[1:-1]
                else:
                    arg_value = constant_scopes.get(importer, {}).get(
                        arg_value.strip(),
                        "{" + arg_value.strip() + "}",
                    )

                base = instance.get("base_url")
                if isinstance(base, str):
                    base_finding = NormalizedFinding(
                        integration_type=IntegrationType.DIRECT_HTTP,
                        language=languages_by_file.get(definition, "unknown"),
                        source_file=definition,
                        line_number=int(instance.get("line_number") or 1),
                        detection_method=DetectionMethod.DATA_FLOW,
                        resolution_status=ResolutionStatus.UNRESOLVED,
                        url_template=base,
                    )
                    base = _apply_global_constants(
                        [base_finding], constants, constant_scopes
                    )[0].url_template
                combined = join_base_and_path(
                    base if isinstance(base, str) else None, arg_value
                )
                if not combined:
                    continue
                has_placeholders = bool(_PLACEHOLDER_RE.search(combined))
                is_absolute = is_absolute_http_url(combined)
                safe_url = (
                    redact_url(combined)
                    if is_absolute and not has_placeholders
                    else None
                )
                evidence = {
                    "pattern": redact_text(line.strip()) or "",
                    "cross_file_http_client": {
                        "definition_file": definition,
                        "definition_symbol": alias,
                        "definition_line": instance.get("line_number"),
                        "http_client_library": instance.get("library"),
                        "base_url": base,
                    },
                }
                updated.append(
                    NormalizedFinding(
                        integration_type=IntegrationType.DIRECT_HTTP,
                        language=languages_by_file.get(importer, "unknown"),
                        url=safe_url,
                        url_template=combined,
                        original_expression=redact_text(arg_expression),
                        http_method=method,
                        http_client_library=instance.get("library") or "http",
                        source_file=importer,
                        line_number=line_no,
                        detection_method=DetectionMethod.DATA_FLOW,
                        resolution_status=(
                            ResolutionStatus.CONFIRMED
                            if safe_url
                            else ResolutionStatus.UNRESOLVED
                            if has_placeholders
                            else ResolutionStatus.INFERRED
                        ),
                        confidence=0.88 if safe_url else 0.55,
                        evidence=evidence,
                    )
                )
    return updated


def _call_arguments(text: str, open_paren: int) -> list[str] | None:
    """Split one balanced call's arguments without evaluating expressions."""
    depth = 1
    quote: str | None = None
    start = open_paren + 1
    arguments: list[str] = []
    index = start
    while index < len(text):
        char = text[index]
        if quote:
            if char == "\\":
                index += 2
                continue
            if char == quote:
                quote = None
        elif char in "\"'`":
            quote = char
        elif char in "([{":
            depth += 1
        elif char in ")]}":
            depth -= 1
            if depth == 0:
                final = text[start:index].strip()
                if final:
                    arguments.append(final)
                return arguments
        elif char == "," and depth == 1:
            arguments.append(text[start:index].strip())
            start = index + 1
        index += 1
    return None


def _link_imported_wrapper_calls(
    findings: list[NormalizedFinding],
    *,
    wrappers_by_file: dict[str, dict[str, dict]],
    imports_by_file: dict[str, dict[str, dict[str, str]]],
    source_texts: dict[str, str],
    constants_by_file: dict[str, dict[str, str]],
    languages_by_file: dict[str, str],
    constants: dict[str, str],
) -> list[NormalizedFinding]:
    """Create call-site findings for imported functions backed by HTTP calls."""
    known_files = set(wrappers_by_file) | set(imports_by_file)
    linked: dict[str, dict[str, tuple[str, str, dict]]] = {}
    for importer, imports in imports_by_file.items():
        for local_name, binding in imports.items():
            definition = _resolve_imported_module(
                importer, binding.get("module", ""), known_files
            )
            if definition is None:
                continue
            imported_name = binding.get("name", "")
            if imported_name == "*":
                for symbol, wrapper in wrappers_by_file.get(definition, {}).items():
                    if wrapper.get("exported") is False:
                        continue
                    linked.setdefault(importer, {})[f"{local_name}.{symbol}"] = (
                        definition,
                        symbol,
                        wrapper,
                    )
                continue
            wrapper = wrappers_by_file.get(definition, {}).get(imported_name)
            if wrapper is None or wrapper.get("exported") is False:
                continue
            linked.setdefault(importer, {})[local_name] = (
                definition,
                imported_name,
                wrapper,
            )

    additions: list[NormalizedFinding] = []
    existing_calls = {
        (finding.source_file, finding.line_number, finding.http_method): finding
        for finding in findings
        if finding.integration_type == IntegrationType.DIRECT_HTTP
    }
    for importer, wrappers in linked.items():
        text = source_texts.get(importer, "")
        for line_no, line in enumerate(text.splitlines(), start=1):
            for alias, (definition, symbol, wrapper) in wrappers.items():
                match = re.search(rf"(?<![\w$]){re.escape(alias)}\s*\(", line)
                if match is None:
                    continue
                args = _call_arguments(line, line.find("(", match.start()))
                index = wrapper.get("url_param_index")
                if args is None or not isinstance(index, int) or index >= len(args):
                    continue
                method = wrapper.get("method")
                if not isinstance(method, str):
                    continue
                existing_call = existing_calls.get((importer, line_no, method))
                arg_expression = args[index]
                arg_value = arg_expression
                if (
                    len(arg_value) >= 2
                    and arg_value[0] in "\"'`"
                    and arg_value[-1] == arg_value[0]
                ):
                    arg_value = arg_value[1:-1]
                else:
                    arg_value = constants_by_file.get(importer, {}).get(
                        arg_value.strip(),
                        "{" + arg_value.strip() + "}",
                    )

                template = wrapper.get("url_template")
                parameter = wrapper.get("parameter_name")
                if not isinstance(template, str) or not isinstance(parameter, str):
                    continue
                template_finding = NormalizedFinding(
                    integration_type=IntegrationType.DIRECT_HTTP,
                    language=languages_by_file.get(definition, "unknown"),
                    source_file=definition,
                    line_number=int(wrapper.get("request_line") or 1),
                    detection_method=DetectionMethod.DATA_FLOW,
                    resolution_status=ResolutionStatus.UNRESOLVED,
                    url_template=template,
                )
                template = (
                    _apply_global_constants(
                        [template_finding], constants, constants_by_file
                    )[0].url_template
                    or template
                )
                replaced = False

                def replace_parameter(
                    match: re.Match[str],
                    parameter=parameter,
                    arg_value=arg_value,
                ) -> str:
                    nonlocal replaced
                    name = (match.group(1) or match.group(2) or "").strip()
                    if name == parameter or name.rsplit(".", 1)[-1] == parameter:
                        replaced = True
                        return arg_value
                    return match.group(0)

                resolved_template = _PLACEHOLDER_RE.sub(
                    replace_parameter, template
                )
                if not replaced:
                    continue
                has_placeholders = bool(_PLACEHOLDER_RE.search(resolved_template))
                is_absolute = is_absolute_http_url(resolved_template)
                safe_url = redact_url(resolved_template) if is_absolute and not has_placeholders else None
                library = str(wrapper.get("library") or "http")
                definition_line = wrapper.get("definition_line")
                request_line = wrapper.get("request_line")
                evidence = {
                    "pattern": redact_text(line.strip()) or "",
                    "wrapper_call": alias,
                    "wrapper_definition": {
                        "source_file": definition,
                        "symbol": symbol,
                        "line_number": definition_line,
                    },
                    "underlying_request": {
                        "source_file": definition,
                        "line_number": request_line,
                        "http_client_library": library,
                        "http_method": method,
                    },
                }
                call_finding = NormalizedFinding(
                    integration_type=IntegrationType.DIRECT_HTTP,
                    language=languages_by_file.get(importer, "unknown"),
                    url=safe_url,
                    url_template=resolved_template,
                    original_expression=redact_text(arg_expression),
                    http_method=method,
                    http_client_library=library,
                    source_file=importer,
                    line_number=line_no,
                    detection_method=DetectionMethod.DATA_FLOW,
                    resolution_status=(
                        ResolutionStatus.CONFIRMED
                        if safe_url
                        else ResolutionStatus.UNRESOLVED
                        if has_placeholders
                        else ResolutionStatus.INFERRED
                    ),
                    confidence=0.88 if safe_url else 0.55,
                    evidence=evidence,
                )
                if existing_call is not None:
                    call_finding = call_finding.model_copy(
                        update={"finding_id": existing_call.finding_id}
                    )
                additions.append(call_finding)
    replacements = {finding.finding_id: finding for finding in additions}
    original_ids = {finding.finding_id for finding in findings}
    return [replacements.get(finding.finding_id, finding) for finding in findings] + [
        finding for finding in additions if finding.finding_id not in original_ids
    ]

logger = get_logger(__name__)

ProgressCallback = Callable[[int, str], None]


class ScanTimeoutError(ScanLimitExceeded):
    """Scan exceeded its time budget."""


class RepositoryScanner:
    """Scan one imported repository workspace (static analysis only)."""

    def __init__(
        self,
        config: ScannerConfig | None = None,
        *,
        registry: AdapterRegistry | None = None,
        language_detector: LanguageDetector | None = None,
        ai_classifier: Any | None = None,
    ) -> None:
        self.config = config or ScannerConfig()
        self.registry = registry or AdapterRegistry()
        self.detector = language_detector or LanguageDetector()
        # Optional validated AI reclassification (deterministic fallback
        # when None/unavailable).  See app.agent.finding_classifier.
        self.ai_classifier = ai_classifier

    def scan(
        self,
        workspace: Path,
        *,
        repository_id: str | None = None,
        scan_id: str | None = None,
        progress_callback: ProgressCallback | None = None,
    ) -> ScanReport:
        started = time.monotonic()
        report = ScanReport(
            repository_id=repository_id,
            scan_id=scan_id,
            status="completed",
        )
        root = validate_workspace(workspace)
        discovered: DiscoveredFiles = discover_files(root, self.config)
        report.files_discovered = len(discovered.source_files) + len(
            discovered.manifests
        )
        report.files_skipped = discovered.files_skipped

        detection = self.detector.detect(discovered.source_files, root)
        report.languages = language_counts_with_manifests(detection)
        specific_supported = self.registry.supported_languages
        has_fallback = self.registry.has_fallback
        report.detected_languages = sorted(report.languages)
        # With a universal fallback every detected language is scanned
        # (dedicated adapter or text patterns); without one, only
        # dedicated-adapter languages count as supported.
        report.supported_languages = sorted(
            l
            for l in report.detected_languages
            if l in specific_supported or has_fallback
        )
        report.unsupported_languages = sorted(
            l for l in report.detected_languages if l not in report.supported_languages
        )

        if progress_callback is not None:
            progress_callback(10, "discovering_files")

        findings: list[NormalizedFinding] = []
        errors: list[dict] = []
        adapter_constants: dict[str, str] = {}
        per_file_constants: dict[str, dict[str, str]] = {}
        per_file_instances: dict[str, dict[str, dict]] = {}
        per_file_wrappers: dict[str, dict[str, dict]] = {}
        per_file_imports: dict[str, dict[str, dict[str, str]]] = {}
        per_file_exports: dict[str, set[str]] = {}
        source_texts: dict[str, str] = {}
        languages_by_file: dict[str, str] = {}
        declared_packages: dict[str, tuple[str | None, str, int]] = {}
        detected_by_path = {d.path: d for d in detection.files}
        fallback = self.registry.fallback()
        total_files = len(discovered.source_files)
        scanned = 0

        def _run_adapter(adapter, context, rel_path: str):
            try:
                return adapter.scan(context)
            except ScanLimitExceeded:
                raise
            except Exception as exc:  # noqa: BLE001 - one bad file never sinks a scan
                report.files_failed += 1
                errors.append(
                    {
                        "source_file": rel_path,
                        "error": f"{type(exc).__name__}: {redact_text(str(exc))}",
                    }
                )
                logger.warning(
                    "Scanner adapter failed for file",
                    extra={"source_file": rel_path},
                )
                return None

        def _covered_by_specific(cand, specific_findings) -> bool:
            cand_url = cand.url or cand.url_template or ""
            for other in specific_findings:
                if other.line_number != cand.line_number:
                    continue
                if (
                    cand.integration_type == IntegrationType.DIRECT_HTTP
                    and other.integration_type == IntegrationType.DIRECT_HTTP
                    and cand.http_method == other.http_method
                    and re.search(r"""['"`]\s*\+\s*['"`]""", cand_url)
                ):
                    concatenated = re.sub(
                        r"""['"`]\s*\+\s*['"`]""", "", cand_url
                    )
                    other_url = other.url or other.url_template or ""
                    if concatenated == other_url:
                        return True
                if (
                    cand.integration_type == IntegrationType.SDK
                    and other.integration_type == IntegrationType.SDK
                    and cand.provider_name
                    and cand.provider_name == other.provider_name
                ):
                    return True
                other_url = other.url or other.url_template or ""
                if cand_url and other_url and (
                    cand_url == other_url
                    or other_url.endswith(cand_url)
                    or cand_url.endswith(other_url)
                    or other_url in cand_url
                    or cand_url in other_url
                ):
                    return True
                # Placeholder-insensitive comparison:
                # ``${process.env.API_URL}/items`` (universal) vs
                # ``${API_URL}/items`` / ``https://host/items`` (adapter).
                if cand_url and other_url:
                    cand_stripped = _PLACEHOLDER_RE.sub("", cand_url)
                    other_stripped = _PLACEHOLDER_RE.sub("", other_url)
                    if len(cand_stripped) > 1 and len(other_stripped) > 1 and (
                        cand_stripped == other_stripped
                        or other_stripped.endswith(cand_stripped)
                        or cand_stripped.endswith(other_stripped)
                    ):
                        return True
            return False

        for source_path in discovered.source_files:
            discovered.check_timeout(self.config)
            detected = detected_by_path.get(source_path)
            language = detected.language if detected else (
                self.detector.language_for_path(source_path) or "text"
            )
            try:
                relative = source_path.resolve().relative_to(root).as_posix()
            except ValueError:
                relative = source_path.name
            specific = (
                self.registry.specific(detected.language) if detected else None
            )
            text = read_source_text(source_path, self.config, discovered)
            if text is None:
                report.files_skipped += 1
                continue
            source_texts[relative] = text
            languages_by_file[relative] = language
            if specific is not None:
                context = AdapterContext(
                    language=detected.language,
                    relative_path=relative,
                    source_text=text,
                )
                result = _run_adapter(specific, context, relative)
                if result is None:
                    continue
                if result.parse_error:
                    report.files_failed += 1
                    errors.append(
                        {"source_file": relative, "error": result.parse_error}
                    )
                findings.extend(result.findings)
                adapter_constants.update(result.constants)
                per_file_constants[relative] = dict(result.constants)
                per_file_instances[relative] = dict(result.http_instances)
                per_file_wrappers[relative] = dict(result.wrapper_functions)
                per_file_imports[relative] = dict(result.module_imports)
                per_file_exports[relative] = set(result.exports)
                scanned += 1
                # Supplemental universal pass for patterns the
                # language adapter is known to miss.  Adapter findings
                # win on (line, url); parse-error files are not
                # supplemented (their text cannot be trusted).
                if fallback is not None and not result.parse_error:
                    uni_context = AdapterContext(
                        language=detected.language,
                        relative_path=relative,
                        source_text=text,
                        supplemental=True,
                    )
                    uni = _run_adapter(fallback, uni_context, relative)
                    if uni is not None:
                        for cand in uni.findings:
                            if not _covered_by_specific(cand, result.findings):
                                findings.append(cand)
                        adapter_constants.update(uni.constants)
                        per_file_constants.setdefault(relative, {}).update(
                            uni.constants
                        )
                        per_file_instances.setdefault(relative, {}).update(
                            uni.http_instances
                        )
                        per_file_wrappers.setdefault(relative, {}).update(
                            uni.wrapper_functions
                        )
                        per_file_imports.setdefault(relative, {}).update(
                            uni.module_imports
                        )
                        per_file_exports.setdefault(relative, set()).update(
                            uni.exports
                        )
            elif fallback is not None:
                context = AdapterContext(
                    language=language,
                    relative_path=relative,
                    source_text=text,
                )
                result = _run_adapter(fallback, context, relative)
                if result is None:
                    continue
                findings.extend(result.findings)
                adapter_constants.update(result.constants)
                per_file_constants[relative] = dict(result.constants)
                per_file_instances[relative] = dict(result.http_instances)
                per_file_wrappers[relative] = dict(result.wrapper_functions)
                per_file_imports[relative] = dict(result.module_imports)
                per_file_exports[relative] = set(result.exports)
                scanned += 1
            else:
                continue
            if progress_callback is not None and total_files:
                pct = 10 + int(70 * scanned / total_files)
                progress_callback(min(pct, 80), "scanning")

        report.files_scanned = scanned

        # Manifests: configuration + dependency analysis.
        for manifest in discovered.manifests:
            discovered.check_timeout(self.config)
            text = read_source_text(manifest, self.config, discovered)
            if text is None:
                report.files_skipped += 1
                continue
            try:
                relative = manifest.resolve().relative_to(root).as_posix()
            except ValueError:
                relative = manifest.name
            context = AdapterContext(
                language="configuration",
                relative_path=relative,
                source_text=text,
            )
            try:
                if Path(relative).name.lower() == "package.json":
                    for dependency in parse_package_json(text):
                        declared_packages[dependency.name.lower()] = (
                            dependency.version,
                            relative,
                            dependency.line_number,
                        )
                config_findings = analyze_config_file(context)
                findings.extend(config_findings)
                # URL-valued config entries (env templates, JSON/YAML)
                # join the cross-file constant table.
                for cfg in config_findings:
                    var_name = cfg.evidence.get("variable_name")
                    if (
                        cfg.url
                        and isinstance(var_name, str)
                        and var_name
                        and Path(relative).name.lower() not in ENV_TEMPLATE_NAMES
                    ):
                        adapter_constants.setdefault(var_name, cfg.url)
                        adapter_constants.setdefault(
                            var_name.rsplit(".", 1)[-1], cfg.url
                        )
                        per_file_constants.setdefault(relative, {})[
                            var_name
                        ] = cfg.url
                        per_file_constants[relative].setdefault(
                            var_name.rsplit(".", 1)[-1], cfg.url
                        )
                findings.extend(analyze_dependencies(context))
            except Exception as exc:  # noqa: BLE001
                report.files_failed += 1
                errors.append(
                    {
                        "source_file": relative,
                        "error": f"{type(exc).__name__}: {redact_text(str(exc))}",
                    }
                )
                logger.warning(
                    "Manifest analysis failed", extra={"source_file": relative}
                )

        source_paths = set(source_texts)
        findings = [
            finding
            for finding in findings
            if not (
                finding.integration_type == IntegrationType.SDK
                and finding.provider_name is None
                and finding.sdk_package
                and _resolve_imported_module(
                    finding.source_file,
                    finding.sdk_package,
                    source_paths,
                )
                is not None
            )
        ]

        emitted_unknown_dependencies: set[str] = set()
        enriched_findings: list[NormalizedFinding] = []
        extra_dependencies: list[NormalizedFinding] = []
        for finding in list(findings):
            package = finding.sdk_package
            package_key = package.lower() if package else ""
            declared = declared_packages.get(package_key)
            if (
                finding.integration_type == IntegrationType.SDK
                and finding.provider_name is None
                and package
                and declared is not None
            ):
                version, manifest_path, manifest_line = declared
                evidence = dict(finding.evidence)
                evidence["dependency_declared"] = True
                finding = finding.model_copy(
                    update={"dependency_version": version, "evidence": evidence}
                )
                if package_key not in emitted_unknown_dependencies:
                    emitted_unknown_dependencies.add(package_key)
                    extra_dependencies.append(
                        NormalizedFinding(
                            integration_type=IntegrationType.DEPENDENCY,
                            language="javascript",
                            sdk_name=package,
                            sdk_package=package,
                            dependency_version=version,
                            source_file=manifest_path,
                            line_number=manifest_line,
                            detection_method=DetectionMethod.DEPENDENCY_ANALYSIS,
                            resolution_status=ResolutionStatus.SDK_DETECTED,
                            confidence=0.35,
                            evidence={
                                "pattern": f"{package} dependency declared",
                                "manifest": "package.json",
                                "sdk_usage_level": "dependency_only",
                                "resolution_reason": "Unknown SDK package declared and independently evidenced by source client usage",
                            },
                        )
                    )
            enriched_findings.append(finding)
        findings = [*enriched_findings, *extra_dependencies]

        if progress_callback is not None:
            progress_callback(90, "normalizing")

        # Stamp context, then deduplicate (first evidence wins).
        stamped = [
            f.with_context(repository_id=repository_id, scan_id=scan_id)
            for f in findings
        ]
        seen: set[tuple] = set()
        unique: list[NormalizedFinding] = []
        for finding in stamped:
            key = finding.dedup_key()
            if key in seen:
                continue
            seen.add(key)
            unique.append(finding)
        unique.sort(
            key=lambda f: (f.source_file, f.line_number, f.integration_type.value)
        )

        # Cross-file constant resolution: placeholders whose variable
        # was defined (as a literal URL/path) in *another* file are
        # substituted conservatively.  Original expressions and
        # locations are preserved; unresolved values stay unresolved.
        global_constants, constant_scopes = _build_constant_scopes(
            per_file_constants,
            per_file_imports,
            per_file_exports,
            languages_by_file,
        )
        unique = _apply_global_constants(
            unique, global_constants, constant_scopes
        )
        unique = _link_imported_http_clients(
            unique,
            instances_by_file=per_file_instances,
            imports_by_file=per_file_imports,
            source_texts=source_texts,
            languages_by_file=languages_by_file,
            constants=global_constants,
            constant_scopes=constant_scopes,
        )
        unique = _link_imported_wrapper_calls(
            unique,
            wrappers_by_file=per_file_wrappers,
            imports_by_file=per_file_imports,
            source_texts=source_texts,
            constants_by_file=constant_scopes,
            languages_by_file=languages_by_file,
            constants=global_constants,
        )
        seen = set()
        deduped: list[NormalizedFinding] = []
        for finding in unique:
            key = finding.dedup_key()
            if key in seen:
                continue
            seen.add(key)
            deduped.append(finding)
        unique = deduped

        # Classify every finding. All findings are retained in the
        # report/persistence for diagnostics; headline counters below
        # describe the primary third-party listing only.
        first_party_domains = set(
            self.config.first_party_domains
        ) | collect_first_party_hosts(unique, adapter_constants)
        classified = enrich_integration_findings(
            classify_findings(unique, first_party_domains=first_party_domains)
        )
        if self.ai_classifier is not None and getattr(
            self.ai_classifier, "available", False
        ):
            try:
                classified = self.ai_classifier.apply(classified)
            except Exception:  # noqa: BLE001 - AI must never break a scan
                logger.warning("AI finding classification failed; using deterministic results")
        integration_records = build_integration_records(classified)
        integration_counts = integration_summary_counts(
            classified, integration_records
        )
        classification_counts: dict[str, int] = {}
        for f in classified:
            key = f.api_classification.value
            classification_counts[key] = classification_counts.get(key, 0) + 1
        api_findings = [
            f
            for f in classified
            if f.integration_category == IntegrationCategory.API_INTEGRATION
        ]

        report.findings = classified
        report.integrations = integration_records
        report.errors = errors
        report.total_findings = len(classified)
        report.third_party_findings = len(api_findings)
        report.classification_counts = classification_counts
        report.integration_category_counts = integration_counts[
            "integration_category_counts"
        ]
        report.internal_findings_skipped = len(classified) - len(api_findings)
        if report.internal_findings_skipped:
            logger.info(
                "Findings outside the third-party listing (diagnostics)",
                extra={
                    "internal_findings_skipped": report.internal_findings_skipped,
                    "classification_counts": classification_counts,
                },
            )
        report.http_requests = sum(
            f.integration_type == IntegrationType.DIRECT_HTTP for f in api_findings
        )
        report.sdk_findings = sum(
            f.integration_type == IntegrationType.SDK for f in api_findings
        )
        report.dependency_findings = sum(
            f.integration_type == IntegrationType.DEPENDENCY for f in classified
        )
        report.configuration_findings = sum(
            f.integration_category
            == IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION
            for f in classified
        )
        sdk_packages = {
            (f.sdk_package or f.sdk_name or "")
            for f in classified
            if f.integration_type == IntegrationType.DEPENDENCY and f.sdk_name
        }
        report.sdk_dependencies = len(sdk_packages)
        report.sdks_detected = sorted(
            {
                record.service_name
                for record in integration_records
                if record.category == IntegrationCategory.API_INTEGRATION
                and record.sdk_name
            }
        )
        report.api_integrations = int(integration_counts["confirmed_api_integrations"])
        report.sdk_integrations_used = int(integration_counts["sdk_integrations_used"])
        report.direct_http_integrations = int(
            integration_counts["direct_http_integrations"]
        )
        report.external_asset_providers = int(
            integration_counts["external_asset_providers"]
        )
        report.external_links = int(integration_counts["external_links"])
        report.unknown_external_findings = int(
            integration_counts["unknown_external_findings"]
        )
        report.unused_sdk_dependencies = int(
            integration_counts["unused_sdk_dependencies"]
        )
        report.critical_high_integrations = int(
            integration_counts["critical_high_integrations"]
        )
        report.unique_api_operations = int(integration_counts["unique_api_operations"])
        report.sdk_dependency_only_integrations = int(
            integration_counts["sdk_dependency_only_integrations"]
        )
        report.monitorable_integrations = int(
            integration_counts["monitorable_integrations"]
        )
        report.excluded_findings = int(integration_counts["excluded_findings"])
        report.unresolved_host_findings = int(
            integration_counts["unresolved_host_findings"]
        )
        report.framework_utility_dependencies = int(
            integration_counts["framework_utility_dependencies"]
        )
        report.unresolved_findings = sum(
            1
            for f in classified
            if f.integration_category == IntegrationCategory.UNKNOWN_EXTERNAL
        )
        report.duration_seconds = round(time.monotonic() - started, 3)

        if progress_callback is not None:
            progress_callback(100, "completed")
        logger.info(
            "Repository scan completed",
            extra={
                "repository_id": repository_id,
                "files_scanned": report.files_scanned,
                "total_findings": report.total_findings,
            },
        )
        return report
