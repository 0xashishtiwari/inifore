"""Language-independent URL expression resolution.

Adapters decompose a URL expression into *parts* — literal text,
variable references, or opaque expressions — and this module combines
them using locally-known string constants.  Resolution is
conservative: anything requiring runtime/machine state stays
unresolved with the original expression preserved.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal
from urllib.parse import urlparse

from app.scanner.redaction import redact_text, redact_url

PartKind = Literal["literal", "variable", "expression", "env"]


@dataclass(frozen=True)
class UrlPart:
    """One fragment of a decomposed URL expression."""

    kind: PartKind
    value: str


@dataclass
class ResolvedUrl:
    """Outcome of resolving a decomposed URL expression."""

    url: str | None = None
    url_template: str | None = None
    original_expression: str | None = None
    resolution_status: str = "unresolved"  # confirmed | inferred | unresolved
    confidence: float = 0.4
    reason: str = "not resolved"
    variables: dict[str, str] = field(default_factory=dict)

    @property
    def is_absolute(self) -> bool:
        return bool(self.url and urlparse(self.url).scheme in {"http", "https"})


def literal(value: str) -> UrlPart:
    return UrlPart("literal", value)


def variable(name: str) -> UrlPart:
    return UrlPart("variable", name)


def expression(text: str) -> UrlPart:
    return UrlPart("expression", text)


def env_reference(name: str) -> UrlPart:
    return UrlPart("env", name)


def is_absolute_http_url(value: str | None) -> bool:
    if not value:
        return False
    parsed = urlparse(value)
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)


def url_origin(value: str | None) -> str | None:
    """Return ``scheme://host[:port]`` for an absolute URL, else None."""
    if not value or not is_absolute_http_url(value):
        return None
    parsed = urlparse(value)
    netloc = parsed.hostname or ""
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    # Preserve IPv6 brackets if present.
    if ":" in (parsed.hostname or "") and not netloc.startswith("["):
        netloc = (
            f"[{parsed.hostname}]:{parsed.port}"
            if parsed.port
            else f"[{parsed.hostname}]"
        )
    return f"{parsed.scheme}://{netloc}"


class UrlResolver:
    """Combine parts with a constant table; never executes source."""

    def __init__(self, constants: dict[str, str] | None = None) -> None:
        self.constants = dict(constants or {})

    def resolve(
        self,
        parts: list[UrlPart],
        *,
        original_expression: str | None = None,
        base_parts: list[UrlPart] | None = None,
    ) -> ResolvedUrl:
        """Resolve ``base_parts + parts`` against known constants."""
        all_parts = list(base_parts or []) + list(parts)
        original = redact_text(
            original_expression or "".join(p.value for p in all_parts)
        )
        variables: dict[str, str] = {}
        template_chunks: list[str] = []
        resolved_chunks: list[str] = []
        unresolved_reasons: list[str] = []

        for part in all_parts:
            if part.kind == "literal":
                template_chunks.append(part.value)
                resolved_chunks.append(part.value)
            elif part.kind == "variable":
                name = part.value
                value = self.constants.get(name)
                if value is None:
                    # Try the trailing component (e.g. ``settings.API_URL``).
                    tail = name.rsplit(".", 1)[-1]
                    value = self.constants.get(tail)
                if value is not None:
                    variables[name] = value
                    template_chunks.append(value)
                    resolved_chunks.append(value)
                else:
                    placeholder = "{" + name + "}"
                    template_chunks.append(placeholder)
                    resolved_chunks.append(placeholder)
                    unresolved_reasons.append(f"unresolved variable: {name}")
            elif part.kind == "env":
                placeholder = "${" + part.value + "}"
                template_chunks.append(placeholder)
                resolved_chunks.append(placeholder)
                variables[part.value] = placeholder
                unresolved_reasons.append(
                    f"environment variable reference not resolved: {part.value}"
                )
            else:  # opaque expression
                placeholder = "{" + part.value + "}"
                template_chunks.append(placeholder)
                resolved_chunks.append(placeholder)
                unresolved_reasons.append(f"unresolved expression: {part.value}")

        template = "".join(template_chunks)
        combined = "".join(resolved_chunks)

        if not unresolved_reasons and is_absolute_http_url(redact_url(combined)):
            clean = redact_url(combined)
            return ResolvedUrl(
                url=clean,
                url_template=clean,
                original_expression=original,
                resolution_status="confirmed",
                confidence=0.88 if variables else 0.95,
                reason="resolved from string literals and local constants"
                if variables
                else "direct string literal URL",
                variables=variables,
            )
        if not unresolved_reasons and combined:
            # Relative path (e.g. axios instance call). Absolute only
            # becomes known relative to a base URL, handled by callers
            # that pass base_parts; without a base it stays a template.
            return ResolvedUrl(
                url=None,
                url_template=combined,
                original_expression=original,
                resolution_status="inferred",
                confidence=0.65,
                reason="relative endpoint path without a resolvable base URL",
                variables=variables,
            )
        return ResolvedUrl(
            url=None,
            url_template=template or None,
            original_expression=original,
            resolution_status="unresolved",
            confidence=0.45,
            reason="; ".join(sorted(set(unresolved_reasons))) or "not resolved",
            variables=variables,
        )

    def resolve_text(
        self, text: str, *, original_expression: str | None = None
    ) -> ResolvedUrl:
        """Resolve a plain string value (already-known text)."""
        return self.resolve([literal(text)], original_expression=original_expression)


def join_base_and_path(base: str | None, path: str | None) -> str | None:
    """Join a base URL and endpoint path with exactly one slash."""
    if not base:
        return path
    if not path:
        return base
    if is_absolute_http_url(path):
        return path
    return base.rstrip("/") + "/" + path.lstrip("/")
