"""Tree-sitter loading helpers shared by grammar-based adapters.

Grammars are optional at runtime: when a grammar package is missing
the adapter falls back to conservative text patterns and reports
``url_extraction`` instead of ``tree_sitter`` detection.
"""

from __future__ import annotations

from typing import Any

_GRAMMAR_LOADERS: dict[str, tuple[str, str]] = {
    # language -> (module, factory attribute)
    "javascript": ("tree_sitter_javascript", "language"),
    "typescript": ("tree_sitter_typescript", "language_typescript"),
    "tsx": ("tree_sitter_typescript", "language_tsx"),
    "java": ("tree_sitter_java", "language"),
    "go": ("tree_sitter_go", "language"),
    "php": ("tree_sitter_php", "language_php"),
    "csharp": ("tree_sitter_c_sharp", "language"),
    "ruby": ("tree_sitter_ruby", "language"),
    "rust": ("tree_sitter_rust", "language"),
    "kotlin": ("tree_sitter_kotlin", "language"),
    "swift": ("tree_sitter_swift", "language"),
}


def load_parser(language: str) -> Any | None:
    """Return a configured ``tree_sitter.Parser`` or ``None``."""
    loader = _GRAMMAR_LOADERS.get(language)
    if loader is None:
        return None
    module_name, factory_name = loader
    try:
        import importlib

        from tree_sitter import Language, Parser

        module = importlib.import_module(module_name)
        factory = getattr(module, factory_name)
        return Parser(Language(factory()))
    except Exception:  # noqa: BLE001 - grammar unavailable -> text fallback
        return None


def parse_tree(parser: Any, source: bytes) -> Any | None:
    try:
        return parser.parse(source)
    except Exception:  # noqa: BLE001
        return None


def node_text(node: Any, source: bytes) -> str:
    try:
        return source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return ""


def walk(node: Any, source: bytes):
    """Yield ``(node, text)`` for every node, depth-first pre-order."""
    stack = [node]
    while stack:
        current = stack.pop()
        yield current, node_text(current, source)
        children = list(current.children)
        stack.extend(reversed(children))
