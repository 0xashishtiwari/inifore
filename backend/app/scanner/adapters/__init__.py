"""Language adapter registry.

Only languages with a real parser, detection rules, source-location
extraction, and tests are registered here.  Detected-but-unregistered
languages (Rust, Kotlin, Swift) stay unsupported until their adapters
land.
"""

from __future__ import annotations

from app.scanner.adapters.base import AdapterContext, AdapterResult, LanguageAdapter
from app.scanner.adapters.generic_text_adapter import (
    CSharpAdapter,
    GoAdapter,
    JavaAdapter,
    PhpAdapter,
    RubyAdapter,
)
from app.scanner.adapters.javascript_adapter import JavaScriptAdapter, TypeScriptAdapter
from app.scanner.adapters.python_adapter import PythonAdapter
from app.scanner.adapters.universal_adapter import UniversalAdapter


def default_adapters() -> list[LanguageAdapter]:
    """Construct the supported adapters (Tier 1 + Tier 2) plus the
    universal fallback (last, so specific adapters always win)."""
    return [
        PythonAdapter(),
        JavaScriptAdapter(),
        TypeScriptAdapter(),
        JavaAdapter(),
        GoAdapter(),
        PhpAdapter(),
        CSharpAdapter(),
        RubyAdapter(),
        UniversalAdapter(),
    ]


class AdapterRegistry:
    """Maps canonical language ids to adapters."""

    def __init__(self, adapters: list[LanguageAdapter] | None = None) -> None:
        self._adapters = list(adapters) if adapters is not None else default_adapters()

    @property
    def adapters(self) -> list[LanguageAdapter]:
        return list(self._adapters)

    @property
    def supported_languages(self) -> set[str]:
        """Languages with a dedicated (non-fallback) adapter."""
        languages: set[str] = set()
        for adapter in self._adapters:
            if getattr(adapter, "is_fallback", False):
                continue
            languages.add(adapter.language)
        return languages

    @property
    def has_fallback(self) -> bool:
        return any(getattr(a, "is_fallback", False) for a in self._adapters)

    def get(self, language: str) -> LanguageAdapter | None:
        for adapter in self._adapters:
            if adapter.supports(language):
                return adapter
        return None

    def specific(self, language: str) -> LanguageAdapter | None:
        """Dedicated adapter for ``language`` (``None`` if only the
        universal fallback handles it)."""
        for adapter in self._adapters:
            if getattr(adapter, "is_fallback", False):
                continue
            if adapter.supports(language):
                return adapter
        return None

    def fallback(self) -> LanguageAdapter | None:
        for adapter in self._adapters:
            if getattr(adapter, "is_fallback", False):
                return adapter
        return None

    def scan(self, context: AdapterContext) -> AdapterResult | None:
        adapter = self.get(context.language)
        if adapter is None:
            return None
        return adapter.scan(context)


__all__ = [
    "AdapterContext",
    "AdapterRegistry",
    "AdapterResult",
    "CSharpAdapter",
    "GoAdapter",
    "JavaAdapter",
    "JavaScriptAdapter",
    "LanguageAdapter",
    "PhpAdapter",
    "PythonAdapter",
    "RubyAdapter",
    "TypeScriptAdapter",
    "UniversalAdapter",
    "default_adapters",
]
