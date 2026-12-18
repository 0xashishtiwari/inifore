"""Contract parsing and normalization for discovery.

`parse_contract` accepts raw bytes from a candidate URL and returns a
validated, normalized contract, or ``None`` with a reason.  Accepted
kinds (content-detected, never assumed from the URL):

- **OpenAPI / Swagger** (JSON or YAML) — spec dict with `openapi` or
  `swagger` key; fingerprint reuses `openapi_diff.fingerprint_contract`.
- **GraphQL introspection** — JSON with `data.__schema` (or bare
  `__schema`); fingerprint summarizes types/fields.
- **JSON Schema** — JSON schema document (`$schema`, or a schema-shaped
  object with `type`/`properties`/`$defs` at the root).

Normalization is canonical JSON (sorted keys, compact separators), so
the normalized hash is stable across key ordering and whitespace.
Nothing is invented: unrecognized or malformed payloads are rejected.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from app.agent.openapi_diff import fingerprint_contract, parse_openapi

CONTRACT_OPENAPI = "openapi"
CONTRACT_GRAPHQL = "graphql"
CONTRACT_JSONSCHEMA = "jsonschema"


@dataclass
class ParsedContract:
    contract_type: str
    fingerprint: dict[str, Any]
    normalized: dict[str, Any]
    normalized_json: str
    normalized_hash: str
    version: str | None


def canonical_json(value: Any) -> str:
    """Deterministic JSON encoding (sorted keys, compact)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def _load_json(body: bytes) -> Any | None:
    try:
        return json.loads(body.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
        return None


def _graphql_fingerprint(schema: dict[str, Any]) -> dict[str, Any]:
    types: list[dict[str, Any]] = []
    raw_types = schema.get("types")
    if isinstance(raw_types, list):
        for entry in raw_types:
            if not isinstance(entry, dict) or not entry.get("name"):
                continue
            fields = entry.get("fields")
            field_names = (
                sorted(f["name"] for f in fields if isinstance(f, dict) and f.get("name"))
                if isinstance(fields, list)
                else []
            )
            types.append(
                {
                    "name": str(entry["name"]),
                    "kind": entry.get("kind"),
                    "fields": field_names,
                    "enumValues": (
                        sorted(
                            v["name"]
                            for v in entry.get("enumValues") or []
                            if isinstance(v, dict) and v.get("name")
                        )
                        if isinstance(entry.get("enumValues"), list)
                        else []
                    ),
                }
            )
    types.sort(key=lambda t: t["name"])
    return {
        "queryType": (schema.get("queryType") or {}).get("name") if isinstance(schema.get("queryType"), dict) else None,
        "mutationType": (schema.get("mutationType") or {}).get("name") if isinstance(schema.get("mutationType"), dict) else None,
        "subscriptionType": (schema.get("subscriptionType") or {}).get("name") if isinstance(schema.get("subscriptionType"), dict) else None,
        "types": types,
    }


def _is_json_schema(doc: dict[str, Any]) -> bool:
    if "$schema" in doc:
        return True
    # Schema-shaped root without an explicit $schema keyword.
    return bool(
        ("properties" in doc or "$defs" in doc or "definitions" in doc)
        and ("type" in doc or "title" in doc or "$id" in doc)
    )


def _jsonschema_fingerprint(doc: dict[str, Any]) -> dict[str, Any]:
    properties = doc.get("properties") if isinstance(doc.get("properties"), dict) else {}

    def dep_type(value: Any) -> Any:
        if isinstance(value, dict):
            return value.get("type")
        return None

    return {
        "title": doc.get("title"),
        "$id": doc.get("$id"),
        "type": doc.get("type"),
        "required": sorted(doc.get("required") or []) if isinstance(doc.get("required"), list) else [],
        "properties": {
            name: {"type": dep_type(properties[name])} for name in sorted(properties)
        },
        "definitions": sorted(
            name
            for container in (doc.get("$defs"), doc.get("definitions"))
            if isinstance(container, dict)
            for name in container
        ),
    }


def parse_contract(body: bytes) -> tuple[ParsedContract | None, str | None]:
    """Parse raw bytes into a normalized contract.

    Returns ``(ParsedContract, None)`` on success or ``(None, reason)``.
    """
    if not body:
        return None, "empty response body"

    # OpenAPI / Swagger (JSON or YAML) first — YAML needs the fallback.
    spec = parse_openapi(body)
    if spec is not None:
        normalized = spec
        fingerprint = fingerprint_contract(spec)
        version = (
            str((spec.get("info") or {}).get("version"))
            if isinstance(spec.get("info"), dict) and (spec.get("info") or {}).get("version") is not None
            else None
        )
        return _finish(CONTRACT_OPENAPI, normalized, fingerprint, version), None

    doc = _load_json(body)
    if doc is None or not isinstance(doc, dict):
        return None, "response is not a JSON contract document"

    # GraphQL introspection result.
    schema = None
    data = doc.get("data")
    if isinstance(data, dict) and isinstance(data.get("__schema"), dict):
        schema = data["__schema"]
    elif isinstance(doc.get("__schema"), dict):
        schema = doc["__schema"]
    if schema is not None:
        fingerprint = _graphql_fingerprint(schema)
        normalized = {"__schema": schema}
        return _finish(CONTRACT_GRAPHQL, normalized, fingerprint, None), None

    if _is_json_schema(doc):
        fingerprint = _jsonschema_fingerprint(doc)
        version = doc.get("version")
        return (
            _finish(
                CONTRACT_JSONSCHEMA,
                doc,
                fingerprint,
                str(version) if version is not None else None,
            ),
            None,
        )

    return None, "unrecognized contract format (not OpenAPI, GraphQL introspection, or JSON Schema)"


def _finish(
    contract_type: str,
    normalized: dict[str, Any],
    fingerprint: dict[str, Any],
    version: str | None,
) -> ParsedContract:
    canonical = canonical_json(normalized)
    return ParsedContract(
        contract_type=contract_type,
        fingerprint=fingerprint,
        normalized=normalized,
        normalized_json=canonical,
        normalized_hash=hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
        version=version,
    )
