"""Universal (language-agnostic) fallback scanner.

Runs over every discovered source file in two modes:

- **Full mode** — the file has no language-specific adapter
  (Vue/Svelte/C/C++/shell/HTML/Rust-adjacent leftovers, unknown
  extensions, extensionless scripts).  Explicit outbound-call
  patterns, URL literals in assignment/collection/call contexts,
  and SDK imports/client constructions are all reported.
- **Supplemental mode** — a language adapter already scanned the
  file.  Only patterns adapters are known to miss are reported
  (XHR, WebSocket, ``window.fetch``, ``$.ajax``, generic client
  verbs with literal URLs, dict/list/kwarg URL literals), and the
  orchestrator drops anything already covered on the same
  (file, line, url).  Simple ``name = "url"`` assignments are left
  to the language adapters, which track whether the constant is
  actually consumed.

Documentation/data files (markdown, text, CSV, logs) are never
scanned: URLs there are prose, not integrations.
"""

from __future__ import annotations

import re

from app.scanner.adapters.base import AdapterContext, AdapterResult, LanguageAdapter
from app.scanner.adapters.generic_text_adapter import logical_statements
from app.scanner.models import (
    DetectionMethod,
    IntegrationType,
    ResolutionStatus,
)
from app.scanner.redaction import redact_url
from app.scanner.sdk_registry import (
    ProviderDef,
    http_client_for_package,
    match_client_pattern,
    provider_for_import,
    provider_for_sdk_package_name,
)
from app.scanner.url_resolution import ResolvedUrl

SKIP_SUFFIXES = frozenset(
    {".md", ".rst", ".txt", ".adoc", ".csv", ".log", ".sum", ".lock"}
)
SKIP_NAMES = frozenset({"go.sum", "cargo.lock", "poetry.lock", "gemfile.lock"})

_SCHEME_PREFIXES = ("http://", "https://", "ws://", "wss://")
_VERB_WORDS = {
    "get": "GET",
    "post": "POST",
    "put": "PUT",
    "patch": "PATCH",
    "delete": "DELETE",
    "head": "HEAD",
    "options": "OPTIONS",
}
_QUOTED_RE = re.compile(
    r'"((?:https?|wss?)://[^"\s]*)"'
    r"|'((?:https?|wss?)://[^'\s]*)'"
    r"|`((?:https?|wss?)://[^`]*)`"
)
_QUOTED_ANY_RE = re.compile(
    r'"((?:\\.|[^"\\])*)"|\'((?:\\.|[^\'\\])*)\'|`((?:\\.|[^`\\])*)`'
)
_IMPORT_RES = (
    re.compile(
        r'''\bimport\s+(?:[\w.*]+\s+from\s+)?["']([^"']+)["']'''
    ),
    re.compile(r"\brequire\s*\(\s*[\"']([^\"']+)[\"']\s*\)"),
    re.compile(r"\bimport\s*\(\s*[\"']([^\"']+)[\"']\s*\)"),
    re.compile(r"^\s*import\s+([\w.]+)\s*;?", re.MULTILINE),
    re.compile(r"^\s*from\s+([\w.]+)\s+import\b", re.MULTILINE),
    re.compile(r"^\s*using\s+([\w.]+)\s*;", re.MULTILINE),
    re.compile(r"^\s*use\s+([A-Za-z_][\w\\]*)\s*;", re.MULTILINE),
    re.compile(r"\brequire(?:_relative)?\s+[\"']([^\"']+)[\"']"),
    re.compile(r"^\s*use\s+([\w:]+)", re.MULTILINE),
)
_VERB_CALL_RE = re.compile(
    r"(?P<obj>[\w$]+(?:(?:::|\.)[\w$]+)*)\s*(?:\.|::)\s*(?P<verb>[A-Za-z]+)\s*\("
)
_INLINE_NEW_RE = re.compile(
    r"new\s+(?P<obj>[\w$]+)\s*\([^)]*\)\s*\.\s*(?P<verb>[A-Za-z]+)\s*\("
)
_INLINE_VERB_METHODS = {
    "getforobject": "GET",
    "getforentity": "GET",
    "postforentity": "POST",
    "postforobject": "POST",
    "patchforobject": "PATCH",
}
_PHP_VERB_RE = re.compile(
    r"(?P<obj>\$?[\w]+)\s*->\s*(?P<verb>[A-Za-z]+)\s*\("
)
_RETROFIT_RE = re.compile(
    r"@(?P<verb>GET|POST|PUT|PATCH|DELETE|HEAD|OPTIONS)\s*\(\s*\"(?P<path>[^\"]*)\""
)
_CURL_RE = re.compile(
    r"\b(curl|wget)\b[^\n;|&]*?\s((?:https?|wss?)://[^\s\"'\\]+)"
)
_X_METHOD_RE = re.compile(r"-X\s+(\w+)|--request\s+(\w+)|--request=(\w+)")


def _strip_quoted(text: str) -> str:
    return _QUOTED_ANY_RE.sub('""', text)


def _bracket_depth(text: str) -> int:
    stripped = _strip_quoted(text)
    return (
        stripped.count("(")
        + stripped.count("[")
        + stripped.count("{")
        - stripped.count(")")
        - stripped.count("]")
        - stripped.count("}")
    )


def _first_arg(stmt: str, open_paren: int) -> tuple[str, int] | None:
    """Text of the first top-level argument after ``stmt[open_paren]=='('``."""
    depth = 1
    quote: str | None = None
    i = open_paren + 1
    start = i
    while i < len(stmt):
        ch = stmt[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'`":
            quote = ch
        elif ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                return stmt[start:i].strip(), i
        elif ch == "," and depth == 1:
            return stmt[start:i].strip(), i
        i += 1
    return None


def _all_args(stmt: str, open_paren: int) -> list[str]:
    """All top-level argument texts of a call starting at ``open_paren``."""
    args: list[str] = []
    rest = stmt[open_paren:]
    # Split rest (starting with '(') on top-level commas.
    depth = 0
    quote: str | None = None
    buf = ""
    i = 0
    while i < len(rest):
        ch = rest[i]
        if quote:
            buf += ch
            if ch == "\\" and i + 1 < len(rest):
                buf += rest[i + 1]
                i += 2
                continue
            if ch == quote:
                quote = None
            i += 1
            continue
        if ch in "\"'`":
            quote = ch
            buf += ch
        elif ch in "([{":
            depth += 1
            if depth > 1 or buf.strip():
                buf += ch
        elif ch in ")]}":
            depth -= 1
            if depth == 0:
                if buf.strip(" (,"):
                    args.append(buf.strip())
                return args
            buf += ch
        elif ch == "," and depth == 1:
            args.append(buf.strip())
            buf = ""
        else:
            buf += ch
        i += 1
    if buf.strip():
        args.append(buf.strip())
    return args


def _literal_value(arg: str) -> str | None:
    """Quoted literal/template content of an argument, else None."""
    arg = arg.strip()
    if len(arg) >= 2 and arg[0] in "\"'`" and arg[-1] == arg[0]:
        inner = arg[1:-1]
        if len(arg) > 2 and arg.startswith(("f\"", "f'", 'b"', "b'")):
            return None
        return inner
    # Prefixed strings: f"...", $"...", @"..."
    m = re.match(r"^[\w$@]{1,2}[\"'`]((?:\\.|[^\"'`\\])*)[\"'`]$", arg, re.DOTALL)
    if m:
        return m.group(1)
    return None


def _is_absolute(value: str) -> bool:
    return value.startswith(_SCHEME_PREFIXES)


def _has_placeholder(value: str) -> bool:
    return bool(re.search(r"\$\{[^}]+\}|\{[A-Za-z_][\w.]*\}", value))


def _generic_sdk_imports(
    context: AdapterContext,
) -> dict[str, tuple[str, int, str]]:
    """Map imported client/class names to non-registry package evidence."""
    imports: dict[str, tuple[str, int, str]] = {}
    stdlib = {
        "abc", "argparse", "asyncio", "collections", "datetime", "functools",
        "http", "io", "json", "logging", "math", "os", "pathlib", "re",
        "socket", "sqlite3", "subprocess", "sys", "time", "typing", "urllib",
    }

    def package_root(specifier: str) -> str:
        parts = specifier.strip().split("/")
        if specifier.startswith("@") and len(parts) > 1:
            return "/".join(parts[:2])
        return parts[0].split(".")[0]

    def accepted(specifier: str) -> bool:
        if not specifier or specifier.startswith((".", "/", "@/")):
            return False
        root = package_root(specifier)
        if root.lower() in stdlib:
            return False
        if provider_for_sdk_package_name(specifier) is not None:
            return False
        ecosystem = "python" if context.language == "python" else "npm"
        return http_client_for_package(ecosystem, root) is None

    for line_no, raw in enumerate(context.lines, start=1):
        line = raw.strip()
        if not line or line.startswith(("#", "//")):
            continue
        if context.language == "python":
            from_match = re.match(
                r"from\s+([\w.]+)\s+import\s+(.+)", line
            )
            if from_match:
                specifier = from_match.group(1)
                if accepted(specifier):
                    for imported in from_match.group(2).split(","):
                        symbol, _, alias = imported.strip().partition(" as ")
                        name = alias.strip() or symbol.strip()
                        if name.isidentifier():
                            imports[name] = (specifier, line_no, line)
                continue
            import_match = re.match(r"import\s+([\w.]+)(?:\s+as\s+(\w+))?", line)
            if import_match and accepted(import_match.group(1)):
                specifier = import_match.group(1)
                alias = import_match.group(2) or specifier.split(".")[0]
                imports[alias] = (specifier, line_no, line)
            continue

        es_import = re.search(
            r"\bimport\s+(.+?)\s+from\s+[\"']([^\"']+)[\"']", line
        )
        if es_import and accepted(es_import.group(2)):
            bindings, specifier = es_import.groups()
            default_match = re.match(r"([A-Za-z_$][\w$]*)", bindings.strip())
            if default_match:
                imports[default_match.group(1)] = (specifier, line_no, line)
            named = re.search(r"\{([^}]+)\}", bindings)
            if named:
                for part in named.group(1).split(","):
                    symbol, _, alias = part.strip().partition(" as ")
                    name = alias.strip() or symbol.strip()
                    if name.isidentifier():
                        imports[name] = (specifier, line_no, line)
            continue
        require_match = re.search(
            r"(?:const|let|var)\s+(\w+)\s*=\s*require\(\s*[\"']([^\"']+)[\"']\s*\)",
            line,
        )
        if require_match and accepted(require_match.group(2)):
            imports[require_match.group(1)] = (
                require_match.group(2),
                line_no,
                line,
            )
    return imports


def _generic_sdk_findings(
    adapter: LanguageAdapter, context: AdapterContext
) -> list:
    """Emit unknown-SDK levels only after imported-client construction/use."""
    imports = _generic_sdk_imports(context)
    if not imports:
        return []
    lines = context.lines
    instances: dict[str, tuple[str, int, str, int, str]] = {}
    init_pattern = re.compile(
        r"(?:(?:const|let|var)\s+)?(?P<instance>[A-Za-z_$][\w$]*)\s*=\s*"
        r"(?:new\s+)?(?P<constructor>[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)?)\s*\("
    )
    from app.scanner.sdk_registry import package_kind

    # Framework/utility imports are still evidenced (one import-level
    # finding per package, classified FRAMEWORK/UTILITY downstream),
    # but their hook results are never tracked as SDK instances, so
    # method calls like router.push() / pathname.startsWith() /
    # cookies().set() are never emitted as SDK operations.
    framework_imports: dict[str, tuple[int, str, str]] = {}
    for line_no, raw in enumerate(lines, start=1):
        if raw.lstrip().startswith(("#", "//")):
            continue
        for match in init_pattern.finditer(raw):
            instance, constructor = match.group("instance", "constructor")
            alias = constructor.split(".")[0]
            imported = imports.get(alias)
            if imported is None:
                continue
            package, import_line, import_text = imported
            kind = package_kind(package)
            is_hook = len(alias) > 3 and alias.startswith("use") and alias[3].isupper()
            if kind is not None or is_hook:
                framework_imports.setdefault(
                    package, (import_line, import_text, kind or "framework")
                )
                continue
            instances[instance] = (package, import_line, import_text, line_no, raw)

    findings = []
    for package, (import_line, import_text, kind) in framework_imports.items():
        findings.append(
            adapter.sdk_package_finding(
                context,
                package,
                line_number=import_line,
                usage_level="imported",
                confidence=0.5,
                evidence={
                    "pattern": import_text[:300],
                    "package_kind": kind,
                    "resolution_reason": (
                        "Framework/utility package usage is application "
                        "infrastructure, not a third-party API integration"
                    ),
                },
            )
        )
    emitted_imports: set[tuple[str, int]] = set()
    emitted_inits: set[tuple[str, int]] = set()
    for instance, (package, import_line, import_text, init_line, init_text) in instances.items():
        import_key = (package, import_line)
        if import_key not in emitted_imports:
            emitted_imports.add(import_key)
            findings.append(
                adapter.sdk_package_finding(
                    context,
                    package,
                    line_number=import_line,
                    usage_level="imported",
                    confidence=0.6,
                    evidence={"pattern": import_text[:300]},
                )
            )
        init_key = (package, init_line)
        if init_key not in emitted_inits:
            emitted_inits.add(init_key)
            findings.append(
                adapter.sdk_package_finding(
                    context,
                    package,
                    line_number=init_line,
                    usage_level="instantiated",
                    confidence=0.75,
                    evidence={"pattern": init_text.strip()[:300]},
                )
            )
        method_pattern = re.compile(
            rf"(?<![\w$]){re.escape(instance)}"
            r"(?P<chain>(?:\.[A-Za-z_$][\w$]*){1,5})\s*\("
        )
        for line_no, raw in enumerate(lines, start=1):
            if line_no == init_line:
                remainder = raw[init_text.find(instance) + len(instance) :]
            else:
                remainder = raw
            match = method_pattern.search(remainder)
            if not match:
                continue
            operation = match.group("chain").lstrip(".")
            findings.append(
                adapter.sdk_package_finding(
                    context,
                    package,
                    line_number=line_no,
                    usage_level="operation",
                    operation=operation,
                    confidence=0.85,
                    evidence={"pattern": raw.strip()[:300]},
                )
            )
    return findings


class UniversalAdapter(LanguageAdapter):
    """Text-pattern adapter used full-mode and supplemental-mode."""

    language = "text"
    is_fallback = True
    detection_method = DetectionMethod.URL_EXTRACTION

    def supports(self, language: str) -> bool:
        return True

    # -- emission helpers -------------------------------------------------

    def _resolved(
        self, value: str, *, stmt: str, absolute_only: bool = False
    ) -> ResolvedUrl:
        value = value.strip()
        placeholder = _has_placeholder(value)
        if _is_absolute(value):
            if placeholder:
                return ResolvedUrl(
                    url=None,
                    url_template=value,
                    original_expression=stmt.strip()[:300],
                    resolution_status="inferred",
                    confidence=0.75,
                    reason="absolute URL template with unresolved path parameters",
                )
            clean = redact_url(value)
            return ResolvedUrl(
                url=clean,
                url_template=clean,
                original_expression=stmt.strip()[:300],
                resolution_status="confirmed",
                confidence=0.9,
                reason="absolute URL literal",
            )
        return ResolvedUrl(
            url=None,
            url_template=value,
            original_expression=stmt.strip()[:300],
            resolution_status="unresolved" if placeholder else "inferred",
            confidence=0.45 if placeholder else 0.65,
            reason="relative endpoint path" if not placeholder else "unresolved template",
        )

    def scan(self, context: AdapterContext) -> AdapterResult:
        result = AdapterResult()
        name_lower = context.relative_path.rsplit("/", 1)[-1].lower()
        suffix = "." + name_lower.rsplit(".", 1)[-1] if "." in name_lower else ""
        if suffix in SKIP_SUFFIXES or name_lower in SKIP_NAMES:
            return result

        supplemental = context.supplemental
        lines = context.source_text.splitlines()

        # <script> regions for HTML-like files: patterns outside
        # scripts (href/src attributes, prose) are not API evidence.
        script_lines: set[int] | None = None
        if context.language in {"html", "vue", "svelte"} or suffix in {
            ".html",
            ".htm",
            ".vue",
            ".svelte",
        }:
            script_lines = set()
            for m in re.finditer(
                r"<script\b[^>]*>(.*?)</script>",
                context.source_text,
                re.DOTALL | re.IGNORECASE,
            ):
                start = context.source_text.count("\n", 0, m.start(1)) + 1
                end = context.source_text.count("\n", 0, m.end(1)) + 1
                script_lines.update(range(start, end + 1))
            if not script_lines:
                script_lines = set(range(1, len(lines) + 1))

        def in_scope(line_no: int) -> bool:
            return script_lines is None or line_no in script_lines

        # Pass 1: imports (known-provider SDK findings + provider set).
        imported_providers: dict[str, ProviderDef] = {}
        seen_imports: set[tuple[int, str]] = set()
        for idx, raw in enumerate(lines, start=1):
            if not in_scope(idx):
                continue
            stripped = raw.lstrip()
            if stripped.startswith(("#", "//")):
                continue
            for pattern in _IMPORT_RES:
                for m in pattern.finditer(raw):
                    spec = m.group(1)
                    if not spec or spec.startswith((".", "/")):
                        continue
                    provider = provider_for_sdk_package_name(
                        spec
                    ) or provider_for_import(raw)
                    if provider is None:
                        continue
                    imported_providers[provider.provider_id] = provider
                    key = (idx, spec)
                    if key in seen_imports:
                        continue
                    seen_imports.add(key)
                    result.findings.append(
                        self.sdk_finding(
                            context,
                            provider,
                            line_number=idx,
                            sdk_package=spec,
                            confidence=0.6,
                            evidence={
                                "pattern": raw.strip()[:300],
                                "sdk_usage_level": "imported",
                            },
                        )
                    )

        emitted: set[tuple[int, str]] = set()
        xhr_vars: set[str] = set()
        sdk_client_seen: set[str] = set()

        def emit_direct(
            line_no: int,
            value: str,
            method: str | None,
            library: str,
            stmt: str,
        ) -> None:
            key = (line_no, value)
            if key in emitted:
                return
            emitted.add(key)
            finding = self.finding_from_resolved(
                context,
                self._resolved(value, stmt=stmt),
                line_number=line_no,
                http_method=method,
                http_client_library=library,
                evidence={"pattern": stmt.strip()[:300]},
                detection_method=DetectionMethod.URL_EXTRACTION,
            )
            result.findings.append(finding)

        def emit_config(
            line_no: int, value: str, stmt: str, ctx_label: str
        ) -> None:
            key = (line_no, value)
            if key in emitted:
                return
            emitted.add(key)
            resolved = self._resolved(value, stmt=stmt)
            finding = self.make_finding(
                context,
                integration_type=IntegrationType.CONFIGURATION,
                line_number=line_no,
                detection_method=DetectionMethod.URL_EXTRACTION,
                resolution_status=(
                    ResolutionStatus.CONFIRMED
                    if resolved.resolution_status == "confirmed"
                    else ResolutionStatus.INFERRED
                    if resolved.resolution_status == "inferred"
                    else ResolutionStatus.UNRESOLVED
                ),
                confidence=min(resolved.confidence, 0.6),
                url=resolved.url,
                url_template=resolved.url_template,
                original_expression=stmt.strip()[:300],
                evidence={
                    "pattern": stmt.strip()[:300],
                    "context": ctx_label,
                    "resolution_reason": "URL literal in a configuration/call-argument context",
                },
            )
            result.findings.append(finding)

        # Pass 2: per-statement call patterns + literal contexts.
        for line_no, stmt in logical_statements(lines):
            if not in_scope(line_no):
                continue
            stripped = stmt.lstrip()
            if stripped.startswith(("#", "//")):
                continue
            flat = " ".join(stmt.split())

            # Track XMLHttpRequest variables.
            xhr_m = re.search(r"([\w$]+)\s*=\s*new\s+XMLHttpRequest\s*\(", stmt)
            if xhr_m:
                xhr_vars.add(xhr_m.group(1))

            # curl / wget shell commands (physical line content).
            for cm in _CURL_RE.finditer(stmt):
                method = "GET"
                mm = _X_METHOD_RE.search(stmt[: cm.start(2)])
                if mm:
                    method = next(g for g in mm.groups() if g).upper()
                emit_direct(line_no, cm.group(2), method, cm.group(1), stmt)

            # fetch(...) incl. window/globalThis/self/this.fetch
            for fm in re.finditer(r"\bfetch\s*\(", stmt):
                got = _first_arg(stmt, fm.end() - 1)
                if not got:
                    continue
                value = _literal_value(got[0])
                if value is None:
                    continue
                method = "GET"
                mm = re.search(r"method\s*:\s*[\"'](\w+)[\"']", stmt[fm.end() :])
                if mm:
                    method = mm.group(1).upper()
                emit_direct(line_no, value, method, "fetch", stmt)

            # XMLHttpRequest .open("METHOD", url)
            for om in re.finditer(r"\.open\s*\(", stmt):
                if xhr_vars or "XMLHttpRequest" in stmt or "XMLHttpRequest" in context.source_text:
                    args = _all_args(stmt, om.end() - 1)
                    if len(args) >= 2:
                        method_v = _literal_value(args[0])
                        url_v = _literal_value(args[1])
                        if method_v and url_v and method_v.upper() in _VERB_WORDS.values():
                            emit_direct(
                                line_no, url_v, method_v.upper(), "XMLHttpRequest", stmt
                            )

            # WebSocket / EventSource / socket.io / sendBeacon
            for wm in re.finditer(r"\b(WebSocket|EventSource)\s*\(", stmt):
                got = _first_arg(stmt, wm.end() - 1)
                if got:
                    value = _literal_value(got[0])
                    if value:
                        emit_direct(line_no, value, None, wm.group(1), stmt)
            for im in re.finditer(r"\bio\s*\(", stmt):
                got = _first_arg(stmt, im.end() - 1)
                if got:
                    value = _literal_value(got[0])
                    if value and _is_absolute(value):
                        emit_direct(line_no, value, None, "socket.io", stmt)
            for sm in re.finditer(r"\bsendBeacon\s*\(", stmt):
                got = _first_arg(stmt, sm.end() - 1)
                if got:
                    value = _literal_value(got[0])
                    if value:
                        emit_direct(line_no, value, "POST", "navigator.sendBeacon", stmt)

            # jQuery $.ajax / $.get / $.post ...
            for jm in re.finditer(r"(?:\$|jQuery)\s*\.\s*(ajax|get|post|put|delete)\s*\(", stmt):
                verb = jm.group(1)
                args = _all_args(stmt, jm.end() - 1)
                if not args:
                    continue
                if verb == "ajax":
                    blob = args[0]
                    url_m = re.search(
                        r"""(?:url|uri)\s*:\s*["']([^"']+)["']|`([^`]+)`""", blob
                    )
                    if url_m:
                        value = url_m.group(1) or url_m.group(2)
                        meth_m = re.search(r"""method\s*:\s*["'](\w+)["']""", blob)
                        emit_direct(
                            line_no,
                            value,
                            meth_m.group(1).upper() if meth_m else "GET",
                            "jquery",
                            stmt,
                        )
                    else:
                        value = _literal_value(args[0])
                        if value:
                            emit_direct(line_no, value, "GET", "jquery", stmt)
                else:
                    value = _literal_value(args[0])
                    if value:
                        emit_direct(
                            line_no, value, _VERB_WORDS.get(verb, "GET"), "jquery", stmt
                        )

            # OkHttp .url(...) / java.net.http .uri(...)
            for bm in re.finditer(r"\.(url|uri)\s*\(", stmt):
                got = _first_arg(stmt, bm.end() - 1)
                if not got:
                    continue
                arg_text = got[0]
                if arg_text.startswith("URI.create("):
                    continue
                value = _literal_value(arg_text)
                if value and _is_absolute(value):
                    emit_direct(
                        line_no,
                        value,
                        "GET",
                        "OkHttp" if bm.group(1) == "url" else "java.net.http",
                        stmt,
                    )

            # new URL("https://...").openConnection()
            if "openConnection" in stmt:
                for nm in re.finditer(r"new\s+URL\s*\(", stmt):
                    got = _first_arg(stmt, nm.end() - 1)
                    if got:
                        value = _literal_value(got[0])
                        if value and _is_absolute(value):
                            emit_direct(
                                line_no, value, "GET", "HttpURLConnection", stmt
                            )

            # Retrofit annotations (full mode only: Java/Kotlin adapters
            # attribute these to the following method line).
            if not supplemental:
                for rm in _RETROFIT_RE.finditer(stmt):
                    emit_direct(
                        line_no, rm.group("path"), rm.group("verb"), "retrofit", stmt
                    )

            # Swift URLSession with an inline absolute URL.
            if "URLSession" in stmt:
                um = _QUOTED_RE.search(stmt)
                if um:
                    value = next(g for g in um.groups() if g is not None)
                    emit_direct(
                        line_no,
                        value,
                        "POST" if "upload" in stmt else "GET",
                        "URLSession",
                        stmt,
                    )

            # Inline constructions: new RestTemplate().getForObject(url, ...)
            for nm2 in _INLINE_NEW_RE.finditer(stmt):
                verb_l = nm2.group("verb").lower()
                method_inline = _INLINE_VERB_METHODS.get(
                    verb_l, _VERB_WORDS.get(verb_l)
                )
                if not method_inline:
                    continue
                iargs = _all_args(stmt, nm2.end() - 1)
                if iargs:
                    ivalue = _literal_value(iargs[0])
                    if ivalue and _is_absolute(ivalue):
                        emit_direct(
                            line_no,
                            ivalue,
                            method_inline,
                            nm2.group("obj"),
                            stmt,
                        )

            # Generic verb calls are accepted only with an absolute URL.
            # Relative paths need a known client or a traced wrapper;
            # method names and suggestive variable names are not evidence.
            for vm_source, pattern in (("dot", _VERB_CALL_RE), ("php", _PHP_VERB_RE)):
                for vm in pattern.finditer(stmt):
                    verb_raw = vm.group("verb")
                    verb = verb_raw.upper().rstrip("ASYNC")
                    obj = vm.group("obj")
                    _ = vm_source
                    args = _all_args(stmt, vm.end() - 1)
                    if not args:
                        continue
                    # request("POST", url) form.
                    if verb_raw.lower() == "request" and len(args) >= 2:
                        mv = _literal_value(args[0])
                        uv = _literal_value(args[1])
                        if (
                            mv
                            and uv
                            and mv.upper() in _VERB_WORDS.values()
                            and _is_absolute(uv)
                        ):
                            emit_direct(
                                line_no, uv, mv.upper(), _library_for(obj), stmt
                            )
                        continue
                    if verb not in _VERB_WORDS.values():
                        continue
                    uv = _literal_value(args[0])
                    if uv is None:
                        continue
                    if _is_absolute(uv):
                        emit_direct(line_no, uv, verb, _library_for(obj), stmt)

            # Literal URL contexts (configuration evidence).
            for lm in _QUOTED_RE.finditer(stmt):
                value = next(g for g in lm.groups() if g is not None)
                prefix = stmt[: lm.start()]
                trimmed = prefix.rstrip()
                prev_char = trimmed[-1] if trimmed else ""
                prev_word_m = re.search(r"([A-Za-z_]+)\s*$", trimmed)
                prev_word = prev_word_m.group(1) if prev_word_m else ""
                label: str | None = None
                if prev_char == ":":
                    label = "object_value"
                elif prev_char in "[{":
                    label = "collection_element"
                elif prev_char == "," and _bracket_depth(prefix) > 0:
                    label = "collection_or_call_element"
                elif prev_char == "(":
                    label = "call_argument"
                elif prev_char == "=":
                    if not supplemental:
                        label = "assignment"
                        name_m = re.search(r"([\w$]+(?:\.[\w$]+)*)\s*=\s*$", trimmed)
                        if name_m:
                            result.constants[name_m.group(1)] = value
                            result.constants.setdefault(
                                name_m.group(1).rsplit(".", 1)[-1], value
                            )
                    elif re.search(r"[(,]\s*[\w$]+\s*=\s*$", trimmed):
                        label = "keyword_or_default_argument"
                elif prev_word == "return":
                    label = "return_value"
                # Absolute template values keep their ${} form.
                if label and (
                    _is_absolute(value)
                    or not supplemental and value.startswith("/")
                ):
                    emit_config(line_no, value, stmt, label)

            # SDK client constructions for providers imported in this file.
            if imported_providers:
                matched = match_client_pattern(
                    stmt, providers=tuple(imported_providers.values())
                )
                if matched:
                    provider, text = matched
                    if provider.provider_id not in sdk_client_seen:
                        sdk_client_seen.add(provider.provider_id)
                        result.findings.append(
                            self.sdk_finding(
                                context,
                                provider,
                                line_number=line_no,
                                sdk_package=provider.provider_id,
                                confidence=0.75,
                                evidence={
                                    "pattern": flat[:300],
                                    "sdk_usage_level": "instantiated",
                                    "matched": text,
                                },
                            )
                        )
        result.findings.extend(_generic_sdk_findings(self, context))
        return result


def _library_for(obj: str) -> str:
    lowered = obj.lower().lstrip("$")
    if "reqwest" in lowered:
        return "reqwest"
    if "axios" in lowered:
        return "axios"
    root = re.split(r"(?:::|\.)", lowered)[-1]
    if root in {"http", "https", "got", "ky"}:
        return root
    return "http"
