"""Manifest/lockfile analysis for HTTP clients and known SDKs.

Only packages that are HTTP clients or registered SDK packages
produce findings; ordinary dependencies are ignored to keep the
signal clean.  Dependency-without-usage findings are explicitly
low confidence.
"""

from __future__ import annotations

import json
import re
import tomllib
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from app.scanner.adapters.base import AdapterContext
from app.scanner.models import (
    DetectionMethod,
    IntegrationType,
    NormalizedFinding,
    ResolutionStatus,
)
from app.scanner.sdk_registry import (
    ProviderDef,
    http_client_for_package,
    is_sdk_package,
)

ECOSYSTEM_BY_FILE = {
    "requirements.txt": "python",
    "pyproject.toml": "python",
    "poetry.lock": "python",
    "pipfile": "python",
    "pipfile.lock": "python",
    "package.json": "npm",
    "package-lock.json": "npm",
    "pnpm-lock.yaml": "npm",
    "yarn.lock": "npm",
    "go.mod": "go",
    "composer.json": "php",
    "composer.lock": "php",
    "gemfile": "ruby",
    "gemfile.lock": "ruby",
    "cargo.toml": "cargo",
    "cargo.lock": "cargo",
    "pom.xml": "java",
}

LANGUAGE_BY_ECOSYSTEM = {
    "python": "python",
    "npm": "javascript",
    "go": "go",
    "php": "php",
    "ruby": "ruby",
    "cargo": "rust",
    "java": "java",
    "dotnet": "csharp",
}


@dataclass(frozen=True)
class Dependency:
    name: str
    version: str | None
    line_number: int


def _clean_version(raw: str | None) -> str | None:
    if not raw:
        return None
    cleaned = raw.strip().strip("\"'").lstrip("^~>=<v ").split(",")[0].strip()
    # Strip range tails like "1.2.*".
    cleaned = cleaned.rstrip(".*")
    return cleaned or None


def _finding(
    context: AdapterContext, dep: Dependency, ecosystem: str
) -> NormalizedFinding | None:
    language = LANGUAGE_BY_ECOSYSTEM.get(ecosystem, ecosystem)
    provider: ProviderDef | None = is_sdk_package(ecosystem, dep.name)
    http_client = http_client_for_package(ecosystem, dep.name)
    line_text = (
        context.source_text.splitlines()[dep.line_number - 1]
        if dep.line_number <= len(context.source_text.splitlines())
        else ""
    )
    if provider is not None:
        return NormalizedFinding(
            integration_type=IntegrationType.DEPENDENCY,
            provider_name=provider.name,
            language=language,
            sdk_name=provider.name,
            sdk_package=dep.name,
            dependency_version=dep.version,
            source_file=context.relative_path,
            line_number=dep.line_number,
            detection_method=DetectionMethod.DEPENDENCY_ANALYSIS,
            resolution_status=ResolutionStatus.SDK_DETECTED,
            confidence=0.35,
            evidence={
                "pattern": line_text.strip()[:300],
                "provider_id": provider.provider_id,
                "manifest": Path(context.relative_path).name,
                "sdk_usage_level": "dependency_only",
                "resolution_reason": "SDK package declared in manifest; no source usage evidence required for this finding level",
            },
        )
    if http_client is not None:
        return NormalizedFinding(
            integration_type=IntegrationType.DEPENDENCY,
            provider_name=None,
            language=language,
            http_client_library=http_client,
            sdk_package=dep.name,
            dependency_version=dep.version,
            source_file=context.relative_path,
            line_number=dep.line_number,
            detection_method=DetectionMethod.DEPENDENCY_ANALYSIS,
            resolution_status=ResolutionStatus.INFERRED,
            confidence=0.35,
            evidence={
                "pattern": line_text.strip()[:300],
                "manifest": Path(context.relative_path).name,
                "sdk_usage_level": "dependency_only",
                "resolution_reason": "HTTP client package declared in manifest; usage is determined by source adapters",
            },
        )
    return None


def parse_requirements(text: str) -> list[Dependency]:
    deps: list[Dependency] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith(
            ("#", "-", "http://", "https://", "git+", "file:")
        ):
            continue
        line = line.split(";")[0].split("#")[0].strip()
        m = re.match(
            r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?\s*(?:(==|>=|<=|~=|!=|>|<)\s*([^\s,]+))?",
            line,
        )
        if m:
            deps.append(Dependency(m.group(1), _clean_version(m.group(3)), idx))
    return deps


def _toml_dependencies(data: dict, text: str) -> list[Dependency]:
    deps: list[Dependency] = []
    lines = text.splitlines()

    def line_of(name: str) -> int:
        for i, raw in enumerate(lines, start=1):
            if name.split("/")[0] in raw and ("=" in raw or name in raw):
                return i
        return 1

    def add(name: str, version: object) -> None:
        deps.append(
            Dependency(
                name,
                _clean_version(str(version)) if version is not None else None,
                line_of(name),
            )
        )

    project = data.get("project") if isinstance(data, dict) else None
    if isinstance(project, dict):
        for entry in project.get("dependencies", []) or []:
            if isinstance(entry, str):
                m = re.match(
                    r"^([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?\s*(?:(==|>=|<=|~=|!=|>|<)\s*([^\s,;]+))?",
                    entry,
                )
                if m:
                    add(m.group(1), m.group(3))
    poetry = (
        (data.get("tool") or {}).get("poetry", {}) if isinstance(data, dict) else {}
    )
    if isinstance(poetry, dict):
        for section in ("dependencies", "dev-dependencies"):
            entries = poetry.get(section) or {}
            if isinstance(entries, dict):
                for name, spec in entries.items():
                    if isinstance(spec, dict):
                        add(name, spec.get("version"))
                    elif isinstance(spec, str):
                        add(name, spec)
    # Poetry lock: [[package]] blocks.
    packages = data.get("package") if isinstance(data, dict) else None
    if isinstance(packages, list):
        for pkg in packages:
            if isinstance(pkg, dict) and pkg.get("name"):
                add(str(pkg["name"]), pkg.get("version"))
    # Pipfile / [packages] style.
    for section_name in ("packages", "dev-packages"):
        section = data.get(section_name) if isinstance(data, dict) else None
        if isinstance(section, dict):
            for name, spec in section.items():
                if isinstance(spec, dict):
                    add(name, spec.get("version"))
                elif isinstance(spec, str):
                    add(name, spec)
                else:
                    add(name, None)
    # Cargo [dependencies]
    deps_section = data.get("dependencies") if isinstance(data, dict) else None
    if isinstance(deps_section, dict):
        for name, spec in deps_section.items():
            if isinstance(spec, dict):
                add(name, spec.get("version"))
            elif isinstance(spec, str):
                add(name, spec)
    return deps


def parse_pyproject(text: str) -> list[Dependency]:
    try:
        data = tomllib.loads(text)
    except Exception:  # noqa: BLE001 - malformed TOML: no findings
        return []
    return _toml_dependencies(data, text)


def parse_package_json(text: str) -> list[Dependency]:
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return []
    deps: list[Dependency] = []
    lines = text.splitlines()

    def line_of(name: str) -> int:
        for i, raw in enumerate(lines, start=1):
            if f'"{name}"' in raw:
                return i
        return 1

    if isinstance(data, dict):
        for section in ("dependencies", "devDependencies", "peerDependencies"):
            entries = data.get(section) or {}
            if isinstance(entries, dict):
                for name, version in entries.items():
                    deps.append(
                        Dependency(name, _clean_version(str(version)), line_of(name))
                    )
    return deps


def parse_package_lock(text: str) -> list[Dependency]:
    deps: list[Dependency] = []
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return deps
    lines = text.splitlines()

    def line_of(name: str) -> int:
        needle = f'"node_modules/{name}"'
        for i, raw in enumerate(lines, start=1):
            if needle in raw or f'"{name}"' in raw:
                return i
        return 1

    candidates: dict[str, object] = {}
    if isinstance(data, dict):
        packages = data.get("packages") or {}
        if isinstance(packages, dict):
            for path, info in packages.items():
                if isinstance(info, dict) and path.startswith("node_modules/"):
                    name = path[len("node_modules/") :].split("/node_modules/")[-1]
                    candidates[name] = info.get("version")
        deps_section = data.get("dependencies") or {}
        if isinstance(deps_section, dict):
            for name, info in deps_section.items():
                if isinstance(info, dict):
                    candidates.setdefault(name, info.get("version"))
    for name, version in candidates.items():
        deps.append(
            Dependency(
                name, _clean_version(str(version)) if version else None, line_of(name)
            )
        )
    return deps


def parse_go_mod(text: str) -> list[Dependency]:
    deps: list[Dependency] = []
    in_require = False
    for idx, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if line.startswith("require ("):
            in_require = True
            continue
        if in_require and line == ")":
            in_require = False
            continue
        m = re.match(r"^(?:require\s+)?([^\s]+)\s+(v[^\s]+)", line)
        if m and (in_require or line.startswith("require")):
            deps.append(Dependency(m.group(1), _clean_version(m.group(2)), idx))
    return deps


def parse_composer(text: str) -> list[Dependency]:
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return []
    deps: list[Dependency] = []
    if isinstance(data, dict):
        for section in ("require", "require-dev"):
            entries = data.get(section) or {}
            if isinstance(entries, dict):
                for name, version in entries.items():
                    if name == "php":
                        continue
                    deps.append(Dependency(name, _clean_version(str(version)), 1))
    return deps


def parse_gemfile(text: str) -> list[Dependency]:
    deps: list[Dependency] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        m = re.search(r"""gem\s+["']([^"']+)["'](?:\s*,\s*["']([^"']+)["'])?""", raw)
        if m:
            deps.append(Dependency(m.group(1), _clean_version(m.group(2)), idx))
    return deps


def parse_gemfile_lock(text: str) -> list[Dependency]:
    deps: list[Dependency] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        m = re.match(r"^\s{4}([A-Za-z0-9_.\-]+) \(([^)]+)\)", raw)
        if m:
            deps.append(Dependency(m.group(1), _clean_version(m.group(2)), idx))
    return deps


def parse_pom(text: str) -> list[Dependency]:
    deps: list[Dependency] = []
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return deps
    ns = ""
    if root.tag.startswith("{"):
        ns = root.tag.split("}")[0] + "}"
    for dep_el in root.iter(f"{ns}dependency"):
        group = dep_el.findtext(f"{ns}groupId")
        artifact = dep_el.findtext(f"{ns}artifactId")
        version = dep_el.findtext(f"{ns}version")
        if artifact:
            name = f"{group}:{artifact}" if group else artifact
            deps.append(Dependency(name, _clean_version(version), 1))
    return deps


def parse_csproj(text: str) -> list[Dependency]:
    deps: list[Dependency] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        m = re.search(
            r"""PackageReference[^>]*Include\s*=\s*["']([^"']+)["'][^>]*(?:Version\s*=\s*["']([^"']+)["'])?""",
            raw,
        )
        if m:
            deps.append(Dependency(m.group(1), _clean_version(m.group(2)), idx))
    return deps


def parse_yarn_lock(text: str) -> list[Dependency]:
    deps: list[Dependency] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        m = re.match(r'^"?([^@\s][^"\s]*)@[^"]*"?:\s*$', raw)
        if m:
            deps.append(Dependency(m.group(1), None, idx))
            continue
        vm = re.match(r'^\s+version\s+"([^"]+)"', raw)
        if vm and deps and deps[-1].version is None:
            deps[-1] = Dependency(
                deps[-1].name, _clean_version(vm.group(1)), deps[-1].line_number
            )
    return deps


def parse_lock_text(text: str) -> list[Dependency]:
    """Best-effort extraction for pnpm/yarn/cargo locks (known pkgs only)."""
    deps: list[Dependency] = []
    for idx, raw in enumerate(text.splitlines(), start=1):
        m = re.search(r"^\s{0,4}(?:/\s*)?([A-Za-z0-9_.\-/]+)@(\d[^\s:)]*)", raw)
        if m:
            deps.append(Dependency(m.group(1), _clean_version(m.group(2)), idx))
            continue
        m = re.search(r'name\s*=\s*"([^"]+)"\s*\n?\s*version\s*=\s*"([^"]+)"', text)
        _ = m
    # Cargo lock pairs (name/version on consecutive lines).
    lines = text.splitlines()
    for i in range(len(lines) - 1):
        nm = re.match(r'\s*name\s*=\s*"([^"]+)"', lines[i])
        vm = re.match(r'\s*version\s*=\s*"([^"]+)"', lines[i + 1])
        if nm and vm:
            deps.append(Dependency(nm.group(1), _clean_version(vm.group(1)), i + 1))
    return deps


def dependencies_for_file(context: AdapterContext) -> list[tuple[Dependency, str]]:
    """Return (dependency, ecosystem) pairs for a manifest context.

    npm manifests (package.json and lockfiles) intentionally produce
    no dependency findings: JS/TS third-party usage is detected from
    source imports/calls, and manifest entries alone are noise.
    """
    name = Path(context.relative_path).name.lower()
    if name in {"package.json", "package-lock.json", "pnpm-lock.yaml", "yarn.lock"}:
        return []
    text = context.source_text
    if name == "requirements.txt":
        return [(d, "python") for d in parse_requirements(text)]
    if name in {"pyproject.toml", "poetry.lock", "pipfile", "cargo.toml"}:
        ecosystem = "cargo" if name == "cargo.toml" else "python"
        return [(d, ecosystem) for d in parse_pyproject(text)]
    if name == "pipfile.lock":
        try:
            data = json.loads(text)
        except (ValueError, TypeError):
            return []
        deps: list[Dependency] = []
        if isinstance(data, dict):
            for section in ("default", "develop"):
                entries = data.get(section) or {}
                if isinstance(entries, dict):
                    for pkg, info in entries.items():
                        version = (
                            info.get("version") if isinstance(info, dict) else None
                        )
                        deps.append(
                            Dependency(
                                pkg,
                                _clean_version(str(version)) if version else None,
                                1,
                            )
                        )
        return [(d, "python") for d in deps]
    if name == "package.json":
        return [(d, "npm") for d in parse_package_json(text)]
    if name == "package-lock.json":
        return [(d, "npm") for d in parse_package_lock(text)]
    if name in {"pnpm-lock.yaml", "yarn.lock"}:
        return (
            [(d, "npm") for d in parse_yarn_lock(text)]
            if name == "yarn.lock"
            else [(d, "npm") for d in parse_lock_text(text)]
        )
    if name == "go.mod":
        return [(d, "go") for d in parse_go_mod(text)]
    if name == "go.sum":
        return []
    if name in {"composer.json", "composer.lock"}:
        return (
            [(d, "php") for d in parse_composer(text)]
            if name == "composer.json"
            else []
        )
    if name == "gemfile":
        return [(d, "ruby") for d in parse_gemfile(text)]
    if name == "gemfile.lock":
        return [(d, "ruby") for d in parse_gemfile_lock(text)]
    if name == "cargo.lock":
        return [(d, "cargo") for d in parse_lock_text(text)]
    if name == "pom.xml":
        return [(d, "java") for d in parse_pom(text)]
    if name.endswith(".csproj"):
        return [(d, "dotnet") for d in parse_csproj(text)]
    if name == "build.gradle" or name == "build.gradle.kts":
        deps: list[Dependency] = []
        for idx, raw in enumerate(text.splitlines(), start=1):
            m = re.search(r"""["']([\w.\-]+):([\w.\-]+):([\w.\-\+]+)["']""", raw)
            if m:
                deps.append(
                    Dependency(
                        f"{m.group(1)}:{m.group(2)}", _clean_version(m.group(3)), idx
                    )
                )
        return [(d, "java") for d in deps]
    return []


def analyze_dependencies(context: AdapterContext) -> list[NormalizedFinding]:
    findings: list[NormalizedFinding] = []
    for dep, ecosystem in dependencies_for_file(context):
        finding = _finding(context, dep, ecosystem)
        if finding is not None:
            findings.append(finding)
    return findings
