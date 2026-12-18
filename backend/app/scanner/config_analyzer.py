"""Configuration-file analysis with strict secret protection.

Onlysample/template env files are read for values; real ``.env``
files are skipped entirely by traversal.  Findings record variable
*names* and safe URL metadata — secret-looking values are never
persisted, logged, or returned.
"""

from __future__ import annotations

import configparser
import json
import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

from app.scanner.adapters.base import AdapterContext
from app.scanner.models import (
    DetectionMethod,
    IntegrationType,
    NormalizedFinding,
    ResolutionStatus,
)
from app.scanner.redaction import is_secret_key, redact_text, redact_url
from app.scanner.sdk_registry import provider_for_domain
from app.scanner.url_resolution import is_absolute_http_url

ENV_TEMPLATE_NAMES = {".env.example", ".env.sample", ".env.template"}

# JSON keys whose URL values are document metadata, never API endpoints.
_JSON_METADATA_KEYS = {
    "$schema",
    "$id",
    "schema",
    "homepage",
    "repository",
    "bugs",
    "author",
    "license",
    "name",
    "version",
    "description",
}

# npm manifests are not scanned as configuration at all (and produce no
# dependency findings either — see dependency_analyzer).  JS/TS SDK usage
# is still detected from source imports and calls.
NPM_MANIFEST_NAMES = {
    "package.json",
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
}
_URL_KEY_HINTS = ("url", "endpoint", "base", "host", "api", "uri", "service")
_ENV_LINE_RE = re.compile(r"^\s*(?:export\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*)$")


def _is_url_key(name: str) -> bool:
    lowered = name.lower()
    return any(hint in lowered for hint in _URL_KEY_HINTS)


def _finding(
    relative_path: str,
    line_number: int,
    *,
    variable_name: str,
    url: str | None,
    evidence: dict,
    language: str = "configuration",
) -> NormalizedFinding:
    safe_url = redact_url(url)
    provider = provider_for_domain(safe_url) if safe_url else None
    return NormalizedFinding(
        integration_type=IntegrationType.CONFIGURATION,
        provider_name=provider.name if provider else None,
        language=language,
        url=safe_url,
        url_template=safe_url,
        original_expression=None,
        source_file=relative_path,
        line_number=line_number,
        detection_method=DetectionMethod.CONFIG_ANALYSIS,
        resolution_status=ResolutionStatus.INFERRED,
        confidence=0.6,
        evidence=evidence,
    )


def analyze_env_template(relative_path: str, text: str) -> list[NormalizedFinding]:
    """Extract URL variable names from a sample/template env file.

    Secret-looking variables contribute only their name (no finding
    value); URL variables contribute the example URL when one is
    present because template files contain placeholders, not secrets.
    """
    findings: list[NormalizedFinding] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _ENV_LINE_RE.match(line)
        if not m:
            continue
        name, value = m.group(1), m.group(2).strip().strip("\"'")
        if is_secret_key(name):
            findings.append(
                _finding(
                    relative_path,
                    idx,
                    variable_name=name,
                    url=None,
                    evidence={
                        "pattern": f"{name}=[REDACTED]",
                        "variable_name": name,
                        "resolution_reason": "secret-like variable in env template; value not recorded",
                    },
                )
            )
            continue
        if _is_url_key(name):
            url = value if is_absolute_http_url(value) else None
            findings.append(
                _finding(
                    relative_path,
                    idx,
                    variable_name=name,
                    url=url,
                    evidence={
                        "pattern": f"{name}=...",
                        "variable_name": name,
                        "resolution_reason": "API/service URL variable declared in env template (example value not treated as confirmed endpoint)",
                    },
                )
            )
    return findings


def _walk_json(node: object, path_keys: list[str], line_hint: int):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _walk_json(value, [*path_keys, str(key)], line_hint)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_json(item, path_keys, line_hint)
    elif isinstance(node, str):
        yield path_keys, node


def analyze_json_config(relative_path: str, text: str) -> list[NormalizedFinding]:
    findings: list[NormalizedFinding] = []
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return findings
    # package.json etc. are handled by the dependency analyzer; skip
    # top-level dependency/script blocks here to avoid double counting.
    if isinstance(data, dict):
        data = {
            k: v
            for k, v in data.items()
            if k
            not in {"dependencies", "devDependencies", "scripts", "lockfileVersion"}
        }
    return _configuration_url_findings(
        relative_path, text, _walk_config_values(data)
    )


def _line_for_value(text: str, value: str, key: str = "") -> int:
    for line_no, line in enumerate(text.splitlines(), start=1):
        if value and value in line:
            return line_no
        if key and key in line:
            return line_no
    return 1


def _walk_config_values(node: object, path_keys: list[str] | None = None):
    keys = path_keys or []
    if isinstance(node, dict):
        for key, value in node.items():
            yield from _walk_config_values(value, [*keys, str(key)])
    elif isinstance(node, list):
        for value in node:
            yield from _walk_config_values(value, keys)
    elif isinstance(node, str):
        yield keys, node


def _configuration_url_findings(
    relative_path: str,
    text: str,
    values,
) -> list[NormalizedFinding]:
    findings: list[NormalizedFinding] = []
    for keys, value in values:
        key_name = keys[-1] if keys else ""
        if is_secret_key(key_name) or not is_absolute_http_url(value):
            continue
        key_path = ".".join(keys)
        line_no = _line_for_value(text, value, key_name)
        findings.append(
            _finding(
                relative_path,
                line_no,
                variable_name=key_name,
                url=value,
                evidence={
                    "pattern": redact_text(f"{key_path}: <url>") or "",
                    "variable_name": key_name,
                    "config_key_path": key_path,
                    "resolution_reason": "URL-valued configuration metadata; treated as inferred, not a confirmed HTTP call",
                },
            )
        )
    return findings


def analyze_toml_config(relative_path: str, text: str) -> list[NormalizedFinding]:
    try:
        data = tomllib.loads(text)
    except (ValueError, TypeError):
        return []
    return _configuration_url_findings(
        relative_path, text, _walk_config_values(data)
    )


def analyze_ini_config(relative_path: str, text: str) -> list[NormalizedFinding]:
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(text)
    except configparser.Error:
        return []
    values = []
    for section in parser.sections():
        for key, value in parser.items(section, raw=True):
            values.append(([section, key], value))
    return _configuration_url_findings(relative_path, text, values)


def analyze_properties_config(
    relative_path: str, text: str
) -> list[NormalizedFinding]:
    values = []
    for raw in text.splitlines():
        if not raw.strip() or raw.lstrip().startswith(("#", "!")):
            continue
        match = re.match(r"\s*([^:=\s]+)\s*[:=]\s*(.*?)\s*$", raw)
        if match:
            values.append(([match.group(1)], match.group(2).strip("\"'")))
    return _configuration_url_findings(relative_path, text, values)


def analyze_xml_config(relative_path: str, text: str) -> list[NormalizedFinding]:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    values: list[tuple[list[str], str]] = []
    for element in root.iter():
        tag = element.tag.rsplit("}", 1)[-1]
        for key, value in element.attrib.items():
            values.append(([tag, key.rsplit("}", 1)[-1]], value))
        if element.text and element.text.strip():
            values.append(([tag], element.text.strip()))
    return _configuration_url_findings(relative_path, text, values)


def analyze_terraform_config(
    relative_path: str, text: str
) -> list[NormalizedFinding]:
    values = []
    for line_no, raw in enumerate(text.splitlines(), start=1):
        match = re.match(
            r'\s*(?P<key>[A-Za-z_][\w.-]*)\s*=\s*["\'](?P<value>[^"\']+)["\']',
            raw,
        )
        if match and not is_secret_key(match.group("key")):
            values.append(([match.group("key")], match.group("value")))
    return _configuration_url_findings(relative_path, text, values)


_YAML_KV_RE = re.compile(
    r"^\s*-\s*([A-Za-z0-9_.\-]+)\s*:\s*(.+)$|^\s*([A-Za-z0-9_.\-]+)\s*:\s*(.+)$"
)


def analyze_yaml_config(relative_path: str, text: str) -> list[NormalizedFinding]:
    findings: list[NormalizedFinding] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        m = _YAML_KV_RE.match(raw)
        if not m:
            continue
        key = (m.group(1) or m.group(3) or "").strip()
        value = (m.group(2) or m.group(4) or "").strip().strip("\"'")
        if not key or is_secret_key(key):
            continue
        if is_absolute_http_url(value):
            findings.append(
                _finding(
                    relative_path,
                    idx,
                    variable_name=key,
                    url=value,
                    evidence={
                        "pattern": f"{key}: <url>",
                        "variable_name": key,
                        "resolution_reason": "URL-valued YAML configuration key; treated as inferred",
                    },
                )
            )
    return findings


def analyze_config_file(context: AdapterContext) -> list[NormalizedFinding]:
    """Dispatch config analysis by file name/kind."""
    name = Path(context.relative_path).name.lower()
    if name in ENV_TEMPLATE_NAMES and not name.startswith(".env.local"):
        return analyze_env_template(context.relative_path, context.source_text)
    if name in NPM_MANIFEST_NAMES:
        return []
    if name.endswith(".json"):
        return analyze_json_config(context.relative_path, context.source_text)
    if name.endswith((".yaml", ".yml")):
        return analyze_yaml_config(context.relative_path, context.source_text)
    if name.endswith(".toml"):
        return analyze_toml_config(context.relative_path, context.source_text)
    if name.endswith((".ini", ".cfg", ".conf")):
        return analyze_ini_config(context.relative_path, context.source_text)
    if name.endswith(".properties"):
        return analyze_properties_config(context.relative_path, context.source_text)
    if name.endswith(".xml"):
        return analyze_xml_config(context.relative_path, context.source_text)
    if name.endswith((".tf", ".tfvars")):
        return analyze_terraform_config(context.relative_path, context.source_text)
    return []
