"""Tree-sitter-backed adapters for Java, Go, PHP, C#, and Ruby.

Each file is first parsed with its Tree-sitter grammar (when
installed).  HTTP detection then applies small language-specific call
patterns over logical statements, using AST-validated string/number
positions for evidence lines.  When no grammar is available the same
patterns run in ``url_extraction`` mode with slightly lower
confidence — findings are never fabricated from a parse failure, the
patterns are purely syntactic text matching over source code.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.scanner.adapters.base import AdapterContext, AdapterResult, LanguageAdapter
from app.scanner.adapters.tree_sitter_common import load_parser, parse_tree
from app.scanner.models import DetectionMethod, IntegrationType, ResolutionStatus
from app.scanner.sdk_registry import (
    match_client_pattern,
    provider_for_import,
    provider_for_sdk_package_name,
)
from app.scanner.url_resolution import (
    UrlPart,
    UrlResolver,
    env_reference,
    expression,
    literal,
    variable,
)

URL_LIKE = ("URL", "ENDPOINT", "BASE", "HOST", "URI")
# Unused-constant configuration findings are only emitted for
# API-shaped names, so plain link constants (SITE_URL, DIRECTIONS_URL,
# WHATSAPP_URL, ...) do not become pseudo-API findings.
API_NAME_HINTS = ("API", "ENDPOINT", "BASE")


def _strip_strings(text: str) -> str:
    """Replace quoted spans with empty quotes (for depth counting)."""
    text = re.sub(r'"(?:\\.|[^"\\])*"', '""', text)
    text = re.sub(r"'(?:\\.|[^'\\])*'", "''", text)
    text = re.sub(r"`(?:\\.|[^`\\])*`", "``", text)
    return text


def logical_statements(lines: list[str]) -> list[tuple[int, str]]:
    """Join lines while brackets are unbalanced; keep the start line."""
    statements: list[tuple[int, str]] = []
    buffer: str | None = None
    start = 0
    depth = 0
    for idx, line in enumerate(lines, start=1):
        if buffer is None:
            buffer = line
            start = idx
        else:
            buffer += "\n" + line
        stripped = _strip_strings(buffer)
        depth = (
            stripped.count("(")
            + stripped.count("[")
            - stripped.count(")")
            - stripped.count("]")
        )
        # Method-chain continuation: next line begins with '.' (fluent
        # builders in Java/C#), so keep accumulating the statement.
        next_line = lines[idx] if idx < len(lines) else ""
        chain_continues = next_line.lstrip().startswith(".")
        if depth <= 0 and not chain_continues:
            statements.append((start, buffer))
            buffer = None
    if buffer is not None:
        statements.append((start, buffer))
    return statements


def split_top_level(expr: str, separator: str) -> list[str]:
    """Split ``expr`` on ``separator`` outside quotes/brackets."""
    parts: list[str] = []
    depth = 0
    quote: str | None = None
    buf = ""
    i = 0
    while i < len(expr):
        ch = expr[i]
        if quote:
            buf += ch
            if ch == "\\" and i + 1 < len(expr):
                buf += expr[i + 1]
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
            buf += ch
        elif ch in ")]}":
            depth -= 1
            buf += ch
        elif depth == 0 and expr.startswith(separator, i):
            # PHP '.' concat must not split decimals/member access.
            if (
                separator == "."
                and (
                    (i > 0 and expr[i - 1].isdigit())
                    or (i + 1 < len(expr) and expr[i + 1].isdigit())
                )
                or separator == "."
                and i > 0
                and expr[i - 1] == "$"
            ):
                buf += ch
            else:
                parts.append(buf)
                buf = ""
                i += len(separator)
                continue
        else:
            buf += ch
        i += 1
    if buf.strip():
        parts.append(buf)
    return parts


def _interpolated_parts(inner: str, language: str) -> list[UrlPart]:
    """Parts for the inside of a quoted string, honoring interpolation."""
    parts: list[UrlPart] = []
    patterns = {
        "ruby": r"#\{([^}]+)\}",
        "csharp": r"(?<!\{)\{([^{}]+)\}(?!\})",
        "php": r"\{\$([^}]+)\}|\$([A-Za-z_][\w]*)",
        "javascript": r"\$\{([^}]+)\}",
        "typescript": r"\$\{([^}]+)\}",
    }
    pattern = patterns.get(language)
    if not pattern or language == "php" and "'" == inner[:0]:
        # Single-quoted PHP strings do not interpolate; handled by caller.
        if language != "php":
            return [literal(inner)]
        return [literal(inner)]
    regex = re.compile(pattern)
    pos = 0
    for m in regex.finditer(inner):
        if m.start() > pos:
            parts.append(literal(inner[pos : m.start()]))
        expr = next(g for g in m.groups() if g is not None)
        parts.append(variable(expr.strip().lstrip("$")))
        pos = m.end()
    if pos < len(inner):
        parts.append(literal(inner[pos:]))
    if not parts:
        parts.append(literal(inner))
    return parts


def expression_to_parts(
    expr: str, language: str, constants: dict[str, str]
) -> list[UrlPart]:
    """Decompose a language expression fragment into URL parts."""
    expr = expr.strip().rstrip(",;")
    if not expr:
        return []
    separators = ["."] if language == "php" else ["+"]
    for sep in separators:
        chunks = split_top_level(expr, sep)
        if len(chunks) > 1:
            parts: list[UrlPart] = []
            for chunk in chunks:
                parts.extend(expression_to_parts(chunk, language, constants))
            return parts
    # Parenthesized
    if expr.startswith("(") and expr.endswith(")"):
        return expression_to_parts(expr[1:-1], language, constants)
    # Quoted strings (with optional prefix: $, @, b, r...)
    m = re.match(r"^([$@brf]{0,2})\"((?:\\.|[^\"\\])*)\"$", expr, re.DOTALL)
    if m:
        prefix, inner = m.group(1), m.group(2)
        if language == "csharp" and "$" in prefix:
            return _interpolated_parts(inner, "csharp")
        if language == "ruby":
            return _interpolated_parts(inner, "ruby")
        if language == "php":
            return _interpolated_parts(inner, "php")
        return [literal(inner)]
    m = re.match(r"^([$@brf]{0,2})'((?:\\.|[^'\\])*)'$", expr, re.DOTALL)
    if m:
        return [literal(m.group(2))]
    m = re.match(r"^`([^`]*)`$", expr, re.DOTALL)
    if m:
        return [literal(m.group(1))]
    # Wrapper calls carrying the real value: URI.create(x), URI.parse(x),
    # new URL(x), url(x), env()/getenv() style lookups.
    call_m = re.match(
        r"^(?:new\s+)?(?:[\w.:\\]+\.)?(URI|Url|URL|Uri)(?:\.create|\.parse)?\s*\((.+)\)$",
        expr,
        re.DOTALL,
    )
    if call_m and (
        "create" in expr
        or "parse" in expr
        or "new" in expr
        or expr.startswith(("URL", "Url"))
    ):
        return expression_to_parts(call_m.group(2), language, constants)
    env_m = re.search(
        r"(?:getenv|env|environ|_ENV|_SERVER)\s*(?:\(|\[)\s*[\"']?([A-Za-z_][\w]*)",
        expr,
    )
    if env_m and ("env" in expr.lower()):
        return [env_reference(env_m.group(1))]
    # Identifiers / member access / $vars / @vars
    if re.fullmatch(r"[@$]?[\w:\\.]+(?:\[[^\]]*\])?", expr):
        name = expr.lstrip("@$")
        name = re.sub(r"\[.*\]", "", name)
        if name.startswith(("process.env.", "ENV.", "_ENV.", "_SERVER.")):
            return [env_reference(name.rsplit(".", 1)[-1].strip("\"'"))]
        if language == "php" and name.startswith("_ENV"):
            key_m = re.search(r"\[\s*[\"']?([\w]+)", expr)
            if key_m:
                return [env_reference(key_m.group(1))]
        return [variable(name)]
    # Method-call operand: keep as opaque expression but try first arg.
    call_m2 = re.match(r"^[\w.:\\$]+\((.+)\)$", expr, re.DOTALL)
    if call_m2:
        first = split_top_level(call_m2.group(1), ",")[0]
        return (
            expression_to_parts(first, language, constants)
            if first.strip("\"'") != first
            else [expression(expr)]
        )
    return [expression(expr)]


@dataclass
class Rule:
    pattern: re.Pattern[str]
    library: str
    method: str | None = (
        None  # fixed, "group:<name>", or None=GET-ish default handling by flag
    )
    default_method: str | None = "GET"
    framework: str | None = None
    url_group: str = "url"
    requires_instance: bool = False
    instance_var_group: str | None = None


@dataclass
class LanguageSpec:
    language: str
    grammar: str
    import_patterns: tuple[re.Pattern[str], ...]
    constant_patterns: tuple[re.Pattern[str], ...]
    class_pattern: re.Pattern[str] | None
    function_pattern: re.Pattern[str] | None
    rules: tuple[Rule, ...] = ()
    brace_scoped: bool = True
    extra_instance_patterns: tuple[tuple[re.Pattern[str], str], ...] = ()


def _r(pattern: str, flags: int = 0) -> re.Pattern[str]:
    return re.compile(pattern, flags)


# URL expression capture: a quoted string, an identifier chain, or a
# concatenation/interpolation expression without top-level commas.
_URL_EXPR = r"""(?P<url>"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|`[^`]*`|[\w.$@:\\\[\]]+(?:\s*\+\s*[\w.$@:\\\[\]"']+(?:\s*\+\s*[\w.$@:\\\[\]"']+)*)?)"""


class _GenericScanner:
    def __init__(
        self, adapter: LanguageAdapter, spec: LanguageSpec, context: AdapterContext
    ) -> None:
        self.adapter = adapter
        self.spec = spec
        self.context = context
        self.result = AdapterResult()
        self.constants: dict[str, str] = {}
        self.used_constants: set[str] = set()
        self.url_constants: dict[str, tuple[int, str]] = {}
        self.instances: dict[str, str] = {}  # var -> library
        self.instance_bases: dict[str, list[UrlPart]] = {}
        self.request_vars: dict[str, tuple[list[UrlPart], str | None, str]] = {}
        self.emitted_requests: set[str] = set()
        self.pending_annotation: tuple[str, str] | None = None  # (method, url-expr)
        self.sdk_import_seen: set[tuple[str, str]] = set()
        self.sdk_inst_seen: set[str] = set()
        self.function_name: str | None = None
        self.class_name: str | None = None
        self._scope_stack: list[tuple[str | None, str | None, int]] = []
        self._depth = 0
        self._ruby_depth = 0
        self._parser_ok = False
        self._suppress_rules = False

    # -- helpers -----------------------------------------------------------

    def resolve_expr(self, expr: str, base_parts: list[UrlPart] | None = None):
        parts = expression_to_parts(expr, self.spec.language, self.constants)
        for part in parts:
            if part.kind == "variable":
                self.used_constants.add(part.value)
                self.used_constants.add(part.value.rsplit(".", 1)[-1])
        return UrlResolver(self.constants).resolve(
            parts, original_expression=expr.strip(), base_parts=base_parts
        )

    def base_parts_for(self, var: str) -> list[UrlPart] | None:
        if var in self.instance_bases:
            return self.instance_bases[var]
        return None

    def emit_http(
        self,
        line: int,
        expr: str,
        method: str | None,
        library: str,
        stmt: str,
        framework: str | None = None,
        base_parts: list[UrlPart] | None = None,
    ) -> None:
        resolved = self.resolve_expr(expr, base_parts=base_parts)
        detection = (
            DetectionMethod.TREE_SITTER
            if self._parser_ok
            else DetectionMethod.URL_EXTRACTION
        )
        conf = (
            resolved.confidence
            if self._parser_ok
            else max(0.3, resolved.confidence - 0.1)
        )
        finding = self.adapter.finding_from_resolved(
            self.context,
            resolved,
            line_number=line,
            http_method=method,
            http_client_library=library,
            function_name=self.function_name,
            class_name=self.class_name,
            evidence={"pattern": stmt.strip()[:300], "code": stmt.strip()[:300]},
            detection_method=detection,
        )
        if conf != resolved.confidence:
            finding = finding.model_copy(update={"confidence": conf})
        if framework:
            finding = finding.model_copy(
                update={
                    "framework": framework,
                    "evidence": {**finding.evidence, "framework_hint": framework},
                }
            )
        self.result.findings.append(finding)

    def emit_config_base(
        self, line: int, expr: str, library: str, stmt: str, var: str | None = None
    ) -> None:
        resolved = self.resolve_expr(expr)
        self.result.findings.append(
            self.adapter.make_finding(
                self.context,
                integration_type=IntegrationType.CONFIGURATION,
                line_number=line,
                detection_method=DetectionMethod.TREE_SITTER
                if self._parser_ok
                else DetectionMethod.URL_EXTRACTION,
                resolution_status=(
                    ResolutionStatus.CONFIRMED
                    if resolved.resolution_status == "confirmed"
                    else ResolutionStatus.INFERRED
                    if resolved.resolution_status == "inferred"
                    else ResolutionStatus.UNRESOLVED
                ),
                confidence=resolved.confidence,
                url=resolved.url,
                url_template=resolved.url_template,
                original_expression=resolved.original_expression,
                http_client_library=library,
                function_name=self.function_name,
                class_name=self.class_name,
                evidence={
                    "pattern": stmt.strip()[:300],
                    "client_initialization": True,
                    "resolution_reason": resolved.reason,
                    **({"base_url_variable": var} if var else {}),
                },
            )
        )

    def track_constants(self, stmt: str, line: int) -> None:
        for pattern in self.spec.constant_patterns:
            m = pattern.search(stmt)
            if not m:
                continue
            name = m.group("name").lstrip("$@")
            rhs = m.group("value").strip()
            parts = expression_to_parts(rhs, self.spec.language, self.constants)
            if parts and all(p.kind in {"literal", "variable", "env"} for p in parts):
                resolved = UrlResolver(self.constants).resolve(
                    parts, original_expression=rhs
                )
                value_text = resolved.url or resolved.url_template
                if value_text:
                    # Only store when the RHS really is string-valued:
                    # resolution of a bare variable with unknown value
                    # would poison the table with "{var}" templates -
                    # keep those too (they are templates), but skip
                    # non-string RHS like numbers/calls, detected by
                    # requiring a quote/interpolation/+ in the RHS or
                    # a known constant/var URL name.
                    looks_string = (
                        any(c in rhs for c in "\"'`")
                        or "+" in rhs
                        or rhs.lstrip("$@").split(".")[-1] in self.constants
                        or any(k in rhs.upper() for k in URL_LIKE)
                    )
                    if looks_string:
                        self.constants[name] = value_text
                        self.constants.setdefault(name.rsplit(".", 1)[-1], value_text)
                        self.result.constants[name] = value_text
                        for part in parts:
                            if part.kind == "variable" and part.value != name:
                                self.used_constants.add(part.value)
                                self.used_constants.add(part.value.rsplit(".", 1)[-1])
                        if resolved.url:
                            self.url_constants[name] = (line, resolved.url)

    def track_instances(self, stmt: str, line: int) -> None:
        for pattern, library in self.spec.extra_instance_patterns:
            m = pattern.search(stmt)
            if m:
                var = m.group("var").lstrip("$@")
                self.instances[var] = library

    def check_sdk(self, stmt: str, line: int) -> None:
        for pattern in self.spec.import_patterns:
            m = pattern.search(stmt)
            if m:
                specifier = m.group("specifier")
                self.result.imports.append(specifier)
                provider = provider_for_sdk_package_name(
                    specifier
                ) or provider_for_import(stmt)
                if provider is not None:
                    key = (provider.provider_id, specifier)
                    if key not in self.sdk_import_seen:
                        self.sdk_import_seen.add(key)
                        self.result.findings.append(
                            self.adapter.sdk_finding(
                                self.context,
                                provider,
                                line_number=line,
                                sdk_package=specifier,
                                confidence=0.6,
                                function_name=self.function_name,
                                class_name=self.class_name,
                                evidence={
                                    "pattern": stmt.strip()[:300],
                                    "sdk_usage_level": "imported",
                                },
                            )
                        )
                return
        matched = match_client_pattern(stmt)
        if matched:
            provider, text = matched
            if provider.provider_id not in self.sdk_inst_seen:
                self.sdk_inst_seen.add(provider.provider_id)
                self.result.findings.append(
                    self.adapter.sdk_finding(
                        self.context,
                        provider,
                        line_number=line,
                        sdk_package=provider.provider_id,
                        confidence=0.7,
                        function_name=self.function_name,
                        class_name=self.class_name,
                        evidence={
                            "pattern": stmt.strip()[:300],
                            "sdk_usage_level": "instantiated",
                            "matched": text,
                        },
                    )
                )

    # -- scope tracking -------------------------------------------------------

    def _update_scope(self, stmt: str) -> None:
        stripped = _strip_strings(stmt)
        if self.spec.brace_scoped:
            before = self._depth
            new_class = self.class_name
            new_func = self.function_name
            pending: list[tuple[str | None, str | None, int]] = []
            if self.spec.class_pattern:
                m = self.spec.class_pattern.search(stmt)
                if m:
                    new_class = m.group("name")
                    pending.append(("__class__", new_class, 0))
            if self.spec.function_pattern:
                m = self.spec.function_pattern.search(stmt)
                if m:
                    new_func = m.group("name")
                    pending.append((new_func, new_func, 0))
            opens = stripped.count("{")
            closes = stripped.count("}")
            self._depth = max(0, before + opens - closes)
            for kind, name, _ in pending:
                # K&R style (brace on the next line): the body depth is
                # the enclosing depth until the "{" line arrives; using
                # before+1 here would pop the entry on the next line.
                body_depth = self._depth if opens else before
                if kind == "__class__":
                    self._scope_stack.append((self.function_name, name, body_depth))
                    self.class_name = name
                else:
                    self._scope_stack.append((name, self.class_name, body_depth))
                    self.function_name = name
            while self._scope_stack and self._scope_stack[-1][2] > self._depth:
                self._scope_stack.pop()
            self.function_name = (
                self._scope_stack[-1][0]
                if self._scope_stack and self._scope_stack[-1][0] != "__class__"
                else self.function_name
            )
            # Recompute current names from the innermost entries.
            fn = None
            cn = None
            for f, c, _d in self._scope_stack:
                if c:
                    cn = c
                if f and f != "__class__":
                    fn = f
                elif f == "__class__":
                    fn = None
            if opens or closes or pending:
                self.function_name = fn
                self.class_name = cn
                if pending and not opens and closes == 0:
                    # Definition line: keep name visible for its own line.
                    for kind, name, _ in pending:
                        if kind == "__class__":
                            self.class_name = name
                        else:
                            self.function_name = name
        else:
            # Ruby/block-keyword scoping.
            stripped_one = stmt.strip()
            class_m = (
                self.spec.class_pattern.search(stmt)
                if self.spec.class_pattern
                else None
            )
            func_m = (
                self.spec.function_pattern.search(stmt)
                if self.spec.function_pattern
                else None
            )
            if class_m:
                self.class_name = class_m.group("name")
                self._scope_stack.append((None, self.class_name, self._ruby_depth + 1))
            if func_m:
                self.function_name = func_m.group("name")
                self._scope_stack.append(
                    (self.function_name, self.class_name, self._ruby_depth + 1)
                )
            opens = len(
                re.findall(
                    r"\b(?:def|class|module|do|if|unless|case|begin|while|until|for)\b",
                    stripped_one,
                )
            )
            closes = len(re.findall(r"^\s*end\b", stmt, flags=re.MULTILINE))
            self._ruby_depth = max(0, self._ruby_depth + opens - closes)
            while self._scope_stack and self._scope_stack[-1][2] > self._ruby_depth:
                self._scope_stack.pop()
            if not class_m and not func_m:
                fn = cn = None
                for f, c, _d in self._scope_stack:
                    if c:
                        cn = c
                    if f:
                        fn = f
                self.function_name = fn
                self.class_name = cn

    # -- rules -----------------------------------------------------------------

    def apply_rules(self, stmt: str, line: int) -> None:
        for rule in self.spec.rules:
            m = rule.pattern.search(stmt)
            if not m:
                continue
            if rule.instance_var_group:
                var = m.group(rule.instance_var_group).lstrip("$@")
                if (
                    rule.requires_instance
                    and var not in self.instances
                    and not _looks_like_http_var(var, self.spec.language)
                ):
                    continue
            method = rule.method
            if method and method.startswith("group:"):
                gname = method.split(":", 1)[1]
                try:
                    method = (m.group(gname) or "").upper() or rule.default_method
                except IndexError:
                    method = rule.default_method
            if method is None:
                method = rule.default_method
            # Explicit method argument (PHP ->request('POST', url)) wins.
            if "method" in rule.pattern.groupindex:
                try:
                    explicit = m.group("method")
                except IndexError:
                    explicit = None
                if explicit:
                    method = explicit.strip("\"'").upper()
            # Verb aliases: java getForObject/postForEntity, php request().
            alias_map = (
                ("GETFOR", "GET"),
                ("POSTFOR", "POST"),
                ("PATCHFOR", "PATCH"),
                (
                    "REQUEST",
                    method if method and method != "REQUEST" else rule.default_method,
                ),
            )
            for prefix, mapped in alias_map:
                if method and method.startswith(prefix):
                    method = mapped or rule.default_method
                    break
            if method in {"GETFOROBJECT", "GETFORENTITY"}:
                method = "GET"
            url_expr = m.group(rule.url_group)
            base_parts = None
            if rule.instance_var_group:
                try:
                    var_name = m.group(rule.instance_var_group).lstrip("$@")
                except IndexError:
                    var_name = ""
                base_parts = self.instance_bases.get(var_name)
            if base_parts is None and rule.library == "resty":
                base_parts = self.instance_bases.get("__resty__")
            self.emit_http(
                line,
                url_expr,
                method,
                rule.library,
                stmt,
                framework=rule.framework,
                base_parts=base_parts,
            )
            return

    # -- main ------------------------------------------------------------------

    def run(self) -> AdapterResult:
        source = self.context.source_text
        parser = load_parser(self.spec.grammar)
        if parser is not None:
            tree = parse_tree(parser, source.encode("utf-8", errors="replace"))
            self._parser_ok = bool(
                tree is not None
                and tree.root_node is not None
                and not tree.root_node.has_error
            )
        lines = source.splitlines()
        for line_no, stmt in logical_statements(lines):
            self._suppress_rules = False
            self._update_scope(stmt)
            self.track_instances(stmt, line_no)
            self.track_constants(stmt, line_no)
            self.check_sdk(stmt, line_no)
            self.language_hooks(stmt, line_no)
            if not self._suppress_rules:
                self.apply_rules(stmt, line_no)
        self.emit_unused_url_constants()
        return self.result

    def emit_unused_url_constants(self) -> None:
        for name, (lineno, text) in self.url_constants.items():
            if name in self.used_constants:
                continue
            line_text = (
                self.context.source_text.splitlines()[lineno - 1]
                if lineno <= len(self.context.source_text.splitlines())
                else ""
            )
            self.result.findings.append(
                self.adapter.make_finding(
                    self.context,
                    integration_type=IntegrationType.CONFIGURATION,
                    line_number=lineno,
                    detection_method=DetectionMethod.TREE_SITTER
                    if self._parser_ok
                    else DetectionMethod.URL_EXTRACTION,
                    resolution_status=ResolutionStatus.INFERRED,
                    confidence=0.6,
                    url=text,
                    url_template=text,
                    original_expression=line_text.strip(),
                    evidence={
                        "pattern": line_text.strip(),
                        "variable_name": name,
                        "resolution_reason": "URL constant defined but not consumed by a detected HTTP call in this file",
                    },
                )
            )

    def language_hooks(self, stmt: str, line: int) -> None:
        """Language-specific statement handling (overridden per spec via hooks)."""
        hook = _HOOKS.get(self.spec.language)
        if hook is not None:
            hook(self, stmt, line)


def _looks_like_http_var(var: str, language: str) -> bool:
    lowered = var.lower().lstrip("$@")
    hints = (
        "client",
        "http",
        "resttemplate",
        "webclient",
        "template",
        "okhttp",
        "guzzle",
        "conn",
        "faraday",
        "api",
        "session",
        "restclient",
        "requestfactory",
    )
    return any(h in lowered for h in hints)


# ---------------------------------------------------------------------------
# Per-language hooks (builder/request variable tracking)
# ---------------------------------------------------------------------------


def _java_hooks(sc: _GenericScanner, stmt: str, line: int) -> None:
    # Track variables bound to builders/requests: x = ...uri(URI.create(u))...
    assign_m = re.search(r"(?:^|[\s;])(\w+)\s*=\s*(.+)$", stmt, re.DOTALL)
    var = assign_m.group(1) if assign_m else None
    uri_m = re.search(r"\.uri\(\s*(?:URI\.create\()?\s*([^)]+?)\)?\s*\)", stmt)
    url_m = re.search(r"\.url\(\s*([^)]+?)\)", stmt)
    if var and (uri_m or url_m):
        expr = (uri_m or url_m).group(1).strip()  # type: ignore[union-attr]
        if expr.startswith("URI.create("):
            expr = expr[len("URI.create(") :].rstrip(")")
        method = None
        mm = re.search(r"\.(GET|POST|PUT|DELETE|PATCH|HEAD)\s*\(", stmt)
        if mm:
            method = mm.group(1)
        elif re.search(r"\.post\s*\(", stmt):
            method = "POST"
        sc.request_vars[var] = (
            expression_to_parts(expr, "java", sc.constants),
            method,
            "java-http",
        )
        if method is not None:
            sc.emit_http(line, expr, method, "java.net.http.HttpClient", stmt)
            sc.emitted_requests.add(var)
            sc._suppress_rules = True
        return
    # builder variable later completed: x = builder.GET().build()
    if var and var in sc.request_vars and var not in sc.emitted_requests:
        mm = re.search(r"\.(GET|POST|PUT|DELETE|PATCH|HEAD)\s*\(", stmt)
        if mm:
            parts, _m, lib = sc.request_vars[var]
            resolved = UrlResolver(sc.constants).resolve(
                parts, original_expression=stmt.strip()
            )
            if resolved.url or resolved.url_template:
                sc.emit_http(line, _parts_to_expr(parts), mm.group(1), lib, stmt)
                sc.emitted_requests.add(var)
                sc._suppress_rules = True
        return
    # client.send(request) / newCall(request): already emitted at build site.
    send_m = re.search(r"\.(?:send|execute|newCall)\s*\(\s*(\w+)", stmt)
    if send_m and send_m.group(1) in sc.emitted_requests:
        sc._suppress_rules = True
        return
    # Retrofit annotations preceding the method signature.
    ann = re.search(r"@(GET|POST|PUT|PATCH|DELETE|HEAD)\s*\(\s*\"([^\"]*)\"\s*\)", stmt)
    if ann:
        sc.pending_annotation = (ann.group(1), f'"{ann.group(2)}"')
        return
    if sc.pending_annotation:
        method, url_expr = sc.pending_annotation
        sc.pending_annotation = None
        if sc.spec.function_pattern and sc.spec.function_pattern.search(stmt):
            sc.emit_http(line, url_expr, method, "retrofit", stmt, framework="Retrofit")
            sc._suppress_rules = True


def _parts_to_expr(parts: list[UrlPart]) -> str:
    out = ""
    for part in parts:
        out += part.value if part.kind == "literal" else "{" + part.value + "}"
    return out


def _go_hooks(sc: _GenericScanner, stmt: str, line: int) -> None:
    var_m = re.search(r"(\w+)\s*:?=\s*http\.NewRequest(?:WithContext)?\s*\(", stmt)
    # NewRequestWithContext(ctx, "GET", url, ...) handled by generic arg regex below.
    m2 = re.search(
        r"http\.NewRequestWithContext\s*\(\s*[^,]+,\s*\"(\w+)\"\s*,\s*([^,)]+)", stmt
    )
    m1 = re.search(r"http\.NewRequest\s*\(\s*\"(\w+)\"\s*,\s*([^,)]+)", stmt)
    m = m2 or m1
    if var_m and m:
        parts = expression_to_parts(m.group(2).strip(), "go", sc.constants)
        sc.request_vars[var_m.group(1)] = (parts, m.group(1).upper(), "net/http")
    setbase = re.search(r"\.SetBaseURL\(\s*([^)]+)\)", stmt)
    if setbase:
        sc.instance_bases["__resty__"] = expression_to_parts(
            setbase.group(1), "go", sc.constants
        )
        sc.emit_config_base(line, setbase.group(1), "resty", stmt)


def _php_hooks(sc: _GenericScanner, stmt: str, line: int) -> None:
    # curl_init($url) / curl_init(url)
    m = re.search(r"(\$\w+)\s*=\s*curl_init\s*\(\s*([^)]*)\)", stmt)
    if m and m.group(2).strip():
        handle = m.group(1).lstrip("$")
        if handle not in sc.emitted_requests:
            sc.request_vars[handle] = (
                expression_to_parts(m.group(2), "php", sc.constants),
                "GET",
                "cURL",
            )
            sc.emit_http(line, m.group(2), "GET", "cURL", stmt)
            sc.emitted_requests.add(handle)
        sc._suppress_rules = True
        return
    # curl_setopt($ch, CURLOPT_URL, url)
    m = re.search(r"curl_setopt\s*\(\s*(\$\w+)\s*,\s*CURLOPT_URL\s*,\s*([^)]+)\)", stmt)
    if m:
        handle = m.group(1).lstrip("$")
        if handle not in sc.emitted_requests:
            sc.emit_http(line, m.group(2), "GET", "cURL", stmt)
            sc.emitted_requests.add(handle)
        sc._suppress_rules = True
        return
    # curl_setopt($ch, CURLOPT_CUSTOMREQUEST, "POST") after emission: ignore.


def _csharp_hooks(sc: _GenericScanner, stmt: str, line: int) -> None:
    # var x = new HttpRequestMessage(HttpMethod.Get, url)
    assign_m = re.search(r"(\w+)\s*=\s*new\s+HttpRequestMessage\s*\(", stmt)
    m = re.search(
        r"new\s+HttpRequestMessage\s*\(\s*(?:HttpMethod\.(\w+)|\"(\w+)\")\s*,\s*([^)]+)\)",
        stmt,
    )
    if m:
        method = (m.group(1) or m.group(2) or "GET").upper()
        if assign_m:
            sc.request_vars[assign_m.group(1)] = (
                expression_to_parts(m.group(3), "csharp", sc.constants),
                method,
                "HttpClient",
            )
            if assign_m.group(1) not in sc.emitted_requests:
                sc.emit_http(line, m.group(3), method, "HttpClient", stmt)
                sc.emitted_requests.add(assign_m.group(1))
        else:
            sc.emit_http(line, m.group(3), method, "HttpClient", stmt)
        return
    # var x = new RestRequest(url, Method.Post)
    assign_m = re.search(r"(\w+)\s*=\s*new\s+RestRequest\s*\(", stmt)
    m = re.search(r"new\s+RestRequest\s*\(\s*([^,)]+)(?:,\s*Method\.(\w+))?", stmt)
    if m:
        method = (m.group(2) or "GET").upper()
        if assign_m:
            sc.request_vars[assign_m.group(1)] = (
                expression_to_parts(m.group(1), "csharp", sc.constants),
                method,
                "RestSharp",
            )
            if assign_m.group(1) not in sc.emitted_requests:
                sc.emit_http(line, m.group(1), method, "RestSharp", stmt)
                sc.emitted_requests.add(assign_m.group(1))
        else:
            sc.emit_http(line, m.group(1), method, "RestSharp", stmt)
        sc._suppress_rules = True
        return
    # new RestClient(url) -> configuration
    m = re.search(r"(\w+)\s*=\s*new\s+RestClient\s*\(\s*([^)]+)\)", stmt)
    if m:
        sc.instances[m.group(1)] = "RestSharp"
        sc.instance_bases[m.group(1)] = expression_to_parts(
            m.group(2), "csharp", sc.constants
        )
        sc.emit_config_base(line, m.group(2), "RestSharp", stmt, var=m.group(1))
        return
    # HttpClient BaseAddress
    m = re.search(r"\.BaseAddress\s*=\s*new\s+Uri\s*\(\s*([^)]+)\)", stmt)
    if m:
        sc.emit_config_base(line, m.group(1), "HttpClient", stmt)
        return
    # client.SendAsync(request) / client.Execute(request): already emitted.
    send_m = re.search(
        r"\.(?:SendAsync|Execute(?:Async)?|GetAsync|PostAsync)\s*\(\s*(\w+)", stmt
    )
    if send_m and send_m.group(1) in sc.emitted_requests:
        sc._suppress_rules = True


def _ruby_hooks(sc: _GenericScanner, stmt: str, line: int) -> None:
    # faraday = Faraday.new(url: "...") / Faraday.new do ... Faraday.new("https://")
    m = re.search(r"(\w+)\s*=\s*Faraday\.new\s*\(\s*(?:url:\s*)?([^)\n]+)\)", stmt)
    if m:
        sc.instances[m.group(1)] = "faraday"
        sc.instance_bases[m.group(1)] = expression_to_parts(
            m.group(2).strip(), "ruby", sc.constants
        )
        sc.emit_config_base(line, m.group(2).strip(), "faraday", stmt, var=m.group(1))
        return
    # conn = Faraday.new(...) { |f| ... } handled above (paren balanced stmt).
    # uri = URI.parse(url) -> constant tracking handles; also track var.
    m = re.search(r"(\w+)\s*=\s*URI(?:\.parse|\.open)?\s*\(\s*([^)]+)\)", stmt)
    if m:
        parts = expression_to_parts(m.group(2), "ruby", sc.constants)
        for part in parts:
            if part.kind == "variable":
                sc.used_constants.add(part.value)
                sc.used_constants.add(part.value.rsplit(".", 1)[-1])
        resolved = UrlResolver(sc.constants).resolve(parts)
        value = resolved.url or resolved.url_template
        if value:
            sc.constants[m.group(1)] = value


_HOOKS = {
    "java": _java_hooks,
    "go": _go_hooks,
    "php": _php_hooks,
    "csharp": _csharp_hooks,
    "ruby": _ruby_hooks,
}


# ---------------------------------------------------------------------------
# Language specifications
# ---------------------------------------------------------------------------


def _java_spec() -> LanguageSpec:
    return LanguageSpec(
        language="java",
        grammar="java",
        import_patterns=(
            _r(r"^\s*import\s+(?:static\s+)?(?P<specifier>[\w.]+)\s*;", re.MULTILINE),
        ),
        constant_patterns=(
            _r(
                r"(?:String|var)\s+(?P<name>\w+)\s*=\s*(?P<value>\"(?:\\.|[^\"\\])*\"|[\w.]+(?:\s*\+\s*(?:\"[^\"]*\"|[\w.]+))*)\s*;"
            ),
            _r(r"(?P<name>[A-Z][A-Z0-9_]*)\s*=\s*(?P<value>\"(?:\\.|[^\"\\])*\")\s*;"),
            _r(r"(?P<name>\w+)\s*=\s*URI\.create\((?P<value>\"(?:\\.|[^\"\\])*\")\)"),
        ),
        class_pattern=_r(r"\b(?:class|interface|enum|record)\s+(?P<name>\w+)"),
        function_pattern=_r(
            r"^\s*(?:public|private|protected|static|final|abstract|synchronized|native|default|\s)+(?:<[^>]+>\s*)?[\w<>\[\],?]+\s+(?P<name>\w+)\s*\([^)]*\)\s*(?:throws[\w\s,]+)?\{?",
            re.MULTILINE,
        ),
        rules=(
            Rule(
                _r(
                    r"(?P<var>\w+)\.(?P<verb>getForObject|getForEntity|postForEntity|postForObject|put|patchForObject|delete|exchange)\s*\(\s*(?P<url>\"[^\"]*\"|[\w.]+(?:\s*\+\s*(?:\"[^\"]*\"|[\w.]+))*)"
                ),
                "Spring RestTemplate",
                method="group:verb",
                default_method="GET",
                framework="Spring",
                requires_instance=True,
                instance_var_group="var",
            ),
            Rule(
                _r(
                    r"\.exchange\s*\(\s*(?P<url>\"[^\"]*\"|\w+(?:\s*\+\s*(?:\"[^\"]*\"|\w+))*)\s*,\s*HttpMethod\.(?P<method>\w+)"
                ),
                "Spring RestTemplate",
                method="group:method",
                framework="Spring",
            ),
            Rule(
                _r(r"\.uri\(\s*(?P<url>URI\.create\([^)]+\)|\"[^\"]+\"|\w+)\s*\)"),
                "WebClient",
                method=None,
                default_method="GET",
                framework="Spring",
            ),
            Rule(
                _r(
                    r"\.url\(\s*(?P<url>\"[^\"]+\"|[\w.]+(?:\s*\+\s*(?:\"[^\"]*\"|[\w.]+))*)\s*\)"
                ),
                "OkHttp",
                method=None,
                default_method="GET",
            ),
        ),
        extra_instance_patterns=(
            (_r(r"(?P<var>\w+)\s*=\s*new\s+RestTemplate\s*\("), "Spring RestTemplate"),
            (_r(r"(?P<var>\w+)\s*=\s*WebClient\.(?:create|builder)"), "WebClient"),
            (_r(r"(?P<var>\w+)\s*=\s*new\s+OkHttpClient\s*\("), "OkHttp"),
            (
                _r(r"(?P<var>\w+)\s*=\s*HttpClient\.(?:newHttpClient|newBuilder)"),
                "java.net.http.HttpClient",
            ),
        ),
    )


def _go_spec() -> LanguageSpec:
    return LanguageSpec(
        language="go",
        grammar="go",
        import_patterns=(
            _r(
                r'"(?P<specifier>github\.com/[^"]+|cloud\.google\.com/go/[^"]+|google\.golang\.org/[^"]+|github\.com/aws/[^"]+)"'
            ),
            _r(r'^\s*(?:[\w.]+\s+)?"(?P<specifier>net/http)"', re.MULTILINE),
        ),
        constant_patterns=(
            _r(
                r"(?:const|var)?\s*(?P<name>\w+)\s*(?::=\s*|=\s*)(?P<value>\"(?:\\.|[^\"\\])*\"|\w+(?:\s*\+\s*(?:\"[^\"]*\"|\w+))*)"
            ),
        ),
        class_pattern=_r(r"\btype\s+(?P<name>\w+)\s+(?:struct|interface)"),
        function_pattern=_r(r"\bfunc\s+(?:\([^)]*\)\s*)?(?P<name>\w+)\s*\("),
        rules=(
            Rule(
                _r(
                    r"\bhttp\.(?P<verb>Get|Post|Head)\s*\(\s*(?P<url>\"[^\"]*\"|`[^`]*`|\w+(?:\s*\+\s*(?:\"[^\"]*\"|\w+))*)"
                ),
                "net/http",
                method="group:verb",
            ),
            Rule(
                _r(
                    r"\bhttp\.NewRequestWithContext\s*\(\s*[^,]+,\s*\"(?P<method>\w+)\"\s*,\s*(?P<url>\"[^\"]*\"|`[^`]*`|\w+(?:\s*\+\s*(?:\"[^\"]*\"|\w+))*)"
                ),
                "net/http",
                method="group:method",
            ),
            Rule(
                _r(
                    r"\bhttp\.NewRequest\s*\(\s*\"(?P<method>\w+)\"\s*,\s*(?P<url>\"[^\"]*\"|`[^`]*`|\w+(?:\s*\+\s*(?:\"[^\"]*\"|\w+))*)"
                ),
                "net/http",
                method="group:method",
            ),
            Rule(
                _r(
                    r"\.(?P<verb>Get|Post|Put|Patch|Delete)\s*\(\s*(?P<url>\"[^\"]*\"|`[^`]*`|\w+(?:\s*\+\s*(?:\"[^\"]*\"|\w+))*)\s*\)"
                ),
                "resty",
                method="group:verb",
            ),
            Rule(
                _r(
                    r"\b(?P<var>\w+)\.(?P<verb>Get|Post|Put|Patch|Delete|Head)\s*\(\s*(?P<url>\"[^\"]*\"|`[^`]*`|\w+(?:\s*\+\s*(?:\"[^\"]*\"|\w+))*)"
                ),
                "net/http",
                method="group:verb",
                requires_instance=False,
            ),
        ),
        extra_instance_patterns=(
            (_r(r"(?P<var>\w+)\s*:?=\s*resty\.New\s*\("), "resty"),
            (_r(r"(?P<var>\w+)\s*:?=\s*http\.Client\s*\{"), "net/http"),
        ),
    )


def _php_spec() -> LanguageSpec:
    return LanguageSpec(
        language="php",
        grammar="php",
        import_patterns=(
            _r(r"^\s*use\s+(?P<specifier>[A-Za-z_\\][\w\\]*)\s*;", re.MULTILINE),
            _r(r"require[^;]*?[\"'](?P<specifier>[^\"']+)[\"']"),
        ),
        constant_patterns=(
            _r(
                r"\$(?P<name>\w+)\s*=\s*(?P<value>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|\$\w+(?:\s*\.\s*(?:\"[^\"]*\"|'[^']*'|\$\w+))*)\s*;"
            ),
            _r(
                r"const\s+(?P<name>\w+)\s*=\s*(?P<value>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*')\s*;"
            ),
        ),
        class_pattern=_r(r"\bclass\s+(?P<name>\w+)"),
        function_pattern=_r(r"\bfunction\s+(?P<name>\w+)\s*\("),
        rules=(
            Rule(
                _r(
                    r"new\s+(?:\\?GuzzleHttp\\Client|Client)\s*\([^)]*\)\s*->\s*(?P<verb>get|post|put|patch|delete|request)\s*\(\s*(?:(?P<method>[\"']\w+[\"'])\s*,\s*)?(?P<url>\"[^\"]*\"|'[^']*'|\$\w+)"
                ),
                "Guzzle",
                method="group:verb",
            ),
            Rule(
                _r(
                    r"\bHttp\s*::\s*(?:withToken\([^)]*\)\s*->\s*|withHeaders\([^)]*\)\s*->\s*)?(?P<verb>get|post|put|patch|delete)\s*\(\s*(?P<url>\"[^\"]*\"|'[^']*'|\$\w+(?:\s*\.\s*(?:\"[^\"]*\"|'[^']*'|\$\w+))*)"
                ),
                "Laravel HTTP client",
                method="group:verb",
                framework="Laravel",
            ),
            Rule(
                _r(
                    r"\bHttp\s*::\s*.*?->\s*(?P<verb>get|post|put|patch|delete)\s*\(\s*(?P<url>\"[^\"]*\"|'[^']*'|\$\w+(?:\s*\.\s*(?:\"[^\"]*\"|'[^']*'|\$\w+))*)"
                ),
                "Laravel HTTP client",
                method="group:verb",
                framework="Laravel",
            ),
            Rule(
                _r(
                    r"(?P<var>\$\w+)\s*->\s*(?P<verb>get|post|put|patch|delete|request)\s*\(\s*(?:(?P<method>[\"']\w+[\"'])\s*,\s*)?(?P<url>\"[^\"]*\"|'[^']*'|\$\w+(?:\s*\.\s*(?:\"[^\"]*\"|'[^']*'|\$\w+))*)"
                ),
                "Guzzle",
                method="group:verb",
                requires_instance=True,
                instance_var_group="var",
            ),
            Rule(
                _r(r"curl_init\s*\(\s*(?P<url>\"[^\"]*\"|'[^']*'|\$\w+)\s*\)"),
                "cURL",
                method=None,
                default_method="GET",
            ),
        ),
        extra_instance_patterns=(
            (
                _r(r"(?P<var>\$\w+)\s*=\s*new\s+(?:\\?GuzzleHttp\\Client|Client)\s*\("),
                "Guzzle",
            ),
        ),
    )


def _csharp_spec() -> LanguageSpec:
    return LanguageSpec(
        language="csharp",
        grammar="csharp",
        import_patterns=(_r(r"^\s*using\s+(?P<specifier>[\w.]+)\s*;", re.MULTILINE),),
        constant_patterns=(
            _r(
                r"(?:string|var|const\s+string)\s+(?P<name>\w+)\s*=\s*(?P<value>\$?\"(?:\\.|[^\"\\])*\"|\w+(?:\s*\+\s*(?:\$?\"[^\"]*\"|\w+))*)\s*;"
            ),
        ),
        class_pattern=_r(r"\bclass\s+(?P<name>\w+)"),
        function_pattern=_r(
            r"^\s*(?:public|private|protected|internal|static|async|virtual|override|sealed|\s)+(?:async\s+)?(?:Task(?:<[\w<>,\s]+\])?|[\w<>]+\s+)(?P<name>\w+)\s*\([^)]*\)\s*\{?",
            re.MULTILINE,
        ),
        rules=(
            Rule(
                _r(
                    r"(?P<var>\w+)\.(?P<verb>Get|Post|Put|Delete|Patch|Head|Options)(?:Async|StringAsync|ByteArrayAsync|StreamAsync)?\s*\(\s*(?P<url>\$?\"[^\"]*\"|\w+(?:\s*\+\s*(?:\$?\"[^\"]*\"|\w+))*)"
                ),
                "HttpClient",
                method="group:verb",
                requires_instance=True,
                instance_var_group="var",
            ),
            Rule(
                _r(
                    r"\b(?P<var>\w+Client)\.(?P<verb>Get|Post|Put|Delete|Patch|Head|Options)(?:Async|StringAsync|ByteArrayAsync|StreamAsync)?\s*\(\s*(?P<url>\$?\"[^\"]*\"|\w+(?:\s*\+\s*(?:\$?\"[^\"]*\"|\w+))*)"
                ),
                "HttpClient",
                method="group:verb",
            ),
            Rule(
                _r(
                    r"(?P<var>\w+)\.Execute(?:Async)?\s*\(\s*(?P<url>\"[^\"]*\"|\w+)\s*\)"
                ),
                "RestSharp",
                method=None,
                default_method="GET",
                requires_instance=True,
                instance_var_group="var",
            ),
        ),
        extra_instance_patterns=(
            (_r(r"(?P<var>\w+)\s*=\s*new\s+HttpClient\s*\("), "HttpClient"),
            (_r(r"(?P<var>\w+)\s*=\s*new\s+RestClient\s*\("), "RestSharp"),
        ),
    )


def _ruby_spec() -> LanguageSpec:
    return LanguageSpec(
        language="ruby",
        grammar="ruby",
        import_patterns=(
            _r(
                r"^\s*require(?:_relative)?\s+[\"'](?P<specifier>[^\"']+)[\"']",
                re.MULTILINE,
            ),
        ),
        constant_patterns=(
            _r(r"(?P<name>@?[\w]+)\s*=\s*(?P<value>\"(?:\\.|[^\"\\])*\")"),
            _r(r"(?P<name>[A-Z][A-Z0-9_]*)\s*=\s*(?P<value>\"(?:\\.|[^\"\\])*\")"),
            _r(r"(?P<name>[A-Z][A-Z0-9_]*)\s*=\s*(?P<value>'[^']*')"),
        ),
        class_pattern=_r(r"\b(?:class|module)\s+(?P<name>[\w:]+)"),
        function_pattern=_r(r"\bdef\s+(?:self\.)?(?P<name>\w+[!?]?)\s*(?:\(|\s|$)"),
        brace_scoped=False,
        rules=(
            Rule(
                _r(
                    r"Net::HTTP\.(?P<verb>get|post|put|patch|delete|head)\s*\(\s*(?:URI(?:\.parse)?\s*\(\s*)?(?P<url>\"[^\"]*\"|'[^']*'|[\w@]+)"
                ),
                "Net::HTTP",
                method="group:verb",
            ),
            Rule(
                _r(
                    r"Net::HTTP::(?P<verb>Get|Post|Put|Patch|Delete|Head)\.new\s*\(\s*(?:URI(?:\.parse)?\s*\(\s*)?(?P<url>\"[^\"]*\"|'[^']*'|[\w@]+)"
                ),
                "Net::HTTP",
                method="group:verb",
            ),
            Rule(
                _r(
                    r"HTTParty\.(?P<verb>get|post|put|patch|delete)\s*\(\s*(?P<url>\"[^\"]*\"|'[^']*'|[\w@]+)"
                ),
                "HTTParty",
                method="group:verb",
            ),
            Rule(
                _r(
                    r"RestClient\.(?P<verb>get|post|put|patch|delete|head)\s*\(\s*(?P<url>\"[^\"]*\"|'[^']*'|[\w@]+)"
                ),
                "rest-client",
                method="group:verb",
            ),
            Rule(
                _r(
                    r"(?P<var>\w+)\.(?P<verb>get|post|put|patch|delete|head)\s*\(\s*(?P<url>\"[^\"]*\"|'[^']*'|[\w@]+)"
                ),
                "faraday",
                method="group:verb",
                requires_instance=True,
                instance_var_group="var",
            ),
        ),
        extra_instance_patterns=(
            (_r(r"(?P<var>\w+)\s*=\s*Faraday\.new"), "faraday"),
            (_r(r"(?P<var>\w+)\s*=\s*Net::HTTP\.new"), "Net::HTTP"),
        ),
    )


SPECS: dict[str, LanguageSpec] = {
    "java": _java_spec(),
    "go": _go_spec(),
    "php": _php_spec(),
    "csharp": _csharp_spec(),
    "ruby": _ruby_spec(),
}


class _SpecAdapter(LanguageAdapter):
    spec_language = ""

    def supports(self, language: str) -> bool:
        return language == self.spec_language

    def scan(self, context: AdapterContext) -> AdapterResult:
        spec = SPECS[self.spec_language]
        scanner = _GenericScanner(self, spec, context)
        return scanner.run()


class JavaAdapter(_SpecAdapter):
    language = "java"
    spec_language = "java"


class GoAdapter(_SpecAdapter):
    language = "go"
    spec_language = "go"


class PhpAdapter(_SpecAdapter):
    language = "php"
    spec_language = "php"


class CSharpAdapter(_SpecAdapter):
    language = "csharp"
    spec_language = "csharp"


class RubyAdapter(_SpecAdapter):
    language = "ruby"
    spec_language = "ruby"
