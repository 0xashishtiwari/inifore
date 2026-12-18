"""OpenAPI fingerprinting and deterministic contract diffing.

The monitor stores a trimmed *fingerprint* of the last seen spec
(info version + per-path/method parameters, request-body requirement,
response codes and component schema property/required lists) instead
of the raw document — specs can be several MB.  Diffs between two
fingerprints classify each change as breaking or not, which drives
the change-event severity and whether a pull request is warranted.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

_HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


@dataclass
class ContractChange:
    """One detected difference between two contract fingerprints."""

    kind: str
    detail: str
    breaking: bool
    path: str | None = None
    method: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "path": self.path,
            "method": self.method,
            "breaking": self.breaking,
            "detail": self.detail,
        }


@dataclass
class ContractDiff:
    """Result of comparing two fingerprints."""

    changes: list[ContractChange] = field(default_factory=list)

    @property
    def has_breaking(self) -> bool:
        return any(change.breaking for change in self.changes)

    @property
    def severity(self) -> str:
        if self.has_breaking:
            return "BREAKING"
        return "NON_BREAKING" if self.changes else "INFO"

    def to_dicts(self) -> list[dict[str, Any]]:
        return [change.to_dict() for change in self.changes]


def parse_openapi(payload: bytes | str | dict[str, Any]) -> dict[str, Any] | None:
    """Parse JSON (or YAML, when available) into a spec dict, else None."""
    if isinstance(payload, dict):
        spec = payload
    else:
        text = payload.decode("utf-8", errors="ignore") if isinstance(payload, bytes) else payload
        text = text.strip()
        if not text:
            return None
        spec = None
        try:
            parsed = json.loads(text)
            if isinstance(parsed, dict):
                spec = parsed
        except (json.JSONDecodeError, TypeError):
            try:
                import yaml  # type: ignore[import-not-found]

                parsed = yaml.safe_load(text)
                if isinstance(parsed, dict):
                    spec = parsed
            except Exception:  # noqa: BLE001 - not YAML either
                spec = None
        if spec is None:
            return None
    if not isinstance(spec, dict):
        return None
    if "openapi" in spec or "swagger" in spec:
        return spec
    return None


def _param_fingerprint(params: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(params, list):
        return out
    for param in params:
        if not isinstance(param, dict):
            continue
        out.append(
            {
                "name": str(param.get("name") or ""),
                "in": str(param.get("in") or ""),
                "required": bool(param.get("required", False)),
            }
        )
    return sorted(out, key=lambda p: (p["in"], p["name"]))


def fingerprint_contract(spec: dict[str, Any]) -> dict[str, Any]:
    """Trimmed, JSON-serializable contract fingerprint of an OpenAPI spec."""
    info = spec.get("info") if isinstance(spec.get("info"), dict) else {}
    paths: dict[str, Any] = {}
    raw_paths = spec.get("paths") if isinstance(spec.get("paths"), dict) else {}
    for path, item in raw_paths.items():
        if not isinstance(item, dict):
            continue
        methods: dict[str, Any] = {}
        # Path-level parameters apply to every method on the path.
        path_params = _param_fingerprint(item.get("parameters"))
        for method in _HTTP_METHODS:
            operation = item.get(method)
            if not isinstance(operation, dict):
                continue
            params = list(path_params)
            own = _param_fingerprint(operation.get("parameters"))
            seen = {(p["in"], p["name"]) for p in params}
            for p in own:
                if (p["in"], p["name"]) not in seen:
                    params.append(p)
                    seen.add((p["in"], p["name"]))
            request_body = operation.get("requestBody")
            body_required = (
                bool(request_body.get("required"))
                if isinstance(request_body, dict)
                else False
            )
            responses = operation.get("responses")
            codes = (
                sorted(str(code) for code in responses)
                if isinstance(responses, dict)
                else []
            )
            methods[method] = {
                "operationId": operation.get("operationId"),
                "parameters": sorted(params, key=lambda p: (p["in"], p["name"])),
                "request_body_required": body_required,
                "responses": codes,
            }
        if methods:
            paths[str(path)] = methods

    schemas: dict[str, Any] = {}
    components = spec.get("components") if isinstance(spec.get("components"), dict) else {}
    raw_schemas = components.get("schemas") if isinstance(components, dict) else None
    definitions = spec.get("definitions") if isinstance(spec.get("definitions"), dict) else None
    for source in (raw_schemas, definitions):
        if not isinstance(source, dict):
            continue
        for name, schema in source.items():
            if not isinstance(schema, dict):
                continue
            props = schema.get("properties")
            required = schema.get("required")
            schemas[str(name)] = {
                "properties": sorted(props.keys()) if isinstance(props, dict) else [],
                "required": sorted(required) if isinstance(required, list) else [],
            }

    return {
        "info": {
            "title": info.get("title"),
            "version": info.get("version"),
        },
        "paths": paths,
        "schemas": schemas,
    }


def _param_key(param: dict[str, Any]) -> tuple[str, str]:
    return (str(param.get("in") or ""), str(param.get("name") or ""))


def diff_contracts(old: dict[str, Any] | None, new: dict[str, Any]) -> ContractDiff:
    """Diff two fingerprints; every change is classified breaking or not."""
    diff = ContractDiff()
    if not old:
        return diff

    old_version = (old.get("info") or {}).get("version")
    new_version = (new.get("info") or {}).get("version")
    if old_version != new_version:
        diff.changes.append(
            ContractChange(
                kind="version_changed",
                breaking=False,
                detail=f"API version changed from {old_version!r} to {new_version!r}",
            )
        )

    old_paths: dict[str, Any] = old.get("paths") or {}
    new_paths: dict[str, Any] = new.get("paths") or {}

    for path in sorted(set(old_paths) - set(new_paths)):
        diff.changes.append(
            ContractChange(
                kind="endpoint_removed",
                breaking=True,
                path=path,
                detail=f"Endpoint {path} was removed",
            )
        )
    for path in sorted(set(new_paths) - set(old_paths)):
        diff.changes.append(
            ContractChange(
                kind="endpoint_added",
                breaking=False,
                path=path,
                detail=f"Endpoint {path} was added",
            )
        )

    for path in sorted(set(old_paths) & set(new_paths)):
        old_methods: dict[str, Any] = old_paths[path] or {}
        new_methods: dict[str, Any] = new_paths[path] or {}
        for method in sorted(set(old_methods) - set(new_methods)):
            diff.changes.append(
                ContractChange(
                    kind="method_removed",
                    breaking=True,
                    path=path,
                    method=method,
                    detail=f"{method.upper()} {path} was removed",
                )
            )
        for method in sorted(set(new_methods) - set(old_methods)):
            diff.changes.append(
                ContractChange(
                    kind="method_added",
                    breaking=False,
                    path=path,
                    method=method,
                    detail=f"{method.upper()} {path} was added",
                )
            )
        for method in sorted(set(old_methods) & set(new_methods)):
            _diff_operation(diff, path, method, old_methods[method], new_methods[method])

    _diff_schemas(diff, old.get("schemas") or {}, new.get("schemas") or {})
    return diff


def _diff_operation(
    diff: ContractDiff,
    path: str,
    method: str,
    old_op: dict[str, Any],
    new_op: dict[str, Any],
) -> None:
    label = f"{method.upper()} {path}"
    old_params = {_param_key(p): p for p in (old_op.get("parameters") or [])}
    new_params = {_param_key(p): p for p in (new_op.get("parameters") or [])}

    for key in sorted(set(old_params) - set(new_params)):
        loc, name = key
        diff.changes.append(
            ContractChange(
                kind="parameter_removed",
                breaking=True,
                path=path,
                method=method,
                detail=f"{label}: parameter '{name}' ({loc}) was removed",
            )
        )
    for key in sorted(set(new_params) - set(old_params)):
        loc, name = key
        required = bool(new_params[key].get("required"))
        diff.changes.append(
            ContractChange(
                kind="parameter_added_required" if required else "parameter_added_optional",
                breaking=required,
                path=path,
                method=method,
                detail=(
                    f"{label}: {'required' if required else 'optional'} parameter "
                    f"'{name}' ({loc}) was added"
                ),
            )
        )
    for key in sorted(set(old_params) & set(new_params)):
        if not old_params[key].get("required") and new_params[key].get("required"):
            loc, name = key
            diff.changes.append(
                ContractChange(
                    kind="parameter_now_required",
                    breaking=True,
                    path=path,
                    method=method,
                    detail=f"{label}: parameter '{name}' ({loc}) is now required",
                )
            )

    if not old_op.get("request_body_required") and new_op.get("request_body_required"):
        diff.changes.append(
            ContractChange(
                kind="request_body_now_required",
                breaking=True,
                path=path,
                method=method,
                detail=f"{label}: request body is now required",
            )
        )

    old_codes = set(old_op.get("responses") or [])
    new_codes = set(new_op.get("responses") or [])
    for code in sorted(old_codes - new_codes):
        diff.changes.append(
            ContractChange(
                kind="response_removed",
                breaking=True,
                path=path,
                method=method,
                detail=f"{label}: response {code} was removed",
            )
        )
    for code in sorted(new_codes - old_codes):
        diff.changes.append(
            ContractChange(
                kind="response_added",
                breaking=False,
                path=path,
                method=method,
                detail=f"{label}: response {code} was added",
            )
        )


def _diff_schemas(
    diff: ContractDiff,
    old_schemas: dict[str, Any],
    new_schemas: dict[str, Any],
) -> None:
    for name in sorted(set(old_schemas) - set(new_schemas)):
        diff.changes.append(
            ContractChange(
                kind="schema_removed",
                breaking=True,
                detail=f"Schema '{name}' was removed",
            )
        )
    for name in sorted(set(old_schemas) & set(new_schemas)):
        old_schema = old_schemas[name] or {}
        new_schema = new_schemas[name] or {}
        old_props = set(old_schema.get("properties") or [])
        new_props = set(new_schema.get("properties") or [])
        for prop in sorted(old_props - new_props):
            diff.changes.append(
                ContractChange(
                    kind="schema_property_removed",
                    breaking=True,
                    detail=f"Schema '{name}': property '{prop}' was removed",
                )
            )
        for prop in sorted(new_props - old_props):
            required_now = prop in set(new_schema.get("required") or [])
            diff.changes.append(
                ContractChange(
                    kind="schema_property_added_required" if required_now else "schema_property_added",
                    breaking=required_now,
                    detail=(
                        f"Schema '{name}': {'required ' if required_now else ''}"
                        f"property '{prop}' was added"
                    ),
                )
            )
        newly_required = set(new_schema.get("required") or []) - set(
            old_schema.get("required") or []
        )
        for prop in sorted(newly_required & old_props & new_props):
            diff.changes.append(
                ContractChange(
                    kind="schema_property_now_required",
                    breaking=True,
                    detail=f"Schema '{name}': property '{prop}' is now required",
                )
            )
