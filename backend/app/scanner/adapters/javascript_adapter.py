"""JavaScript/TypeScript adapter using Tree-sitter.

Covers ``fetch``, axios (module, aliases, and ``axios.create``
instances with ``baseURL``), node-fetch, got, ky, node http/https,
template literals, string concatenation, simple constant propagation,
and SDK imports/instantiations/operations.  A conservative line-based
fallback (``url_extraction``) runs when no grammar is installed.
"""

from __future__ import annotations

import re
from typing import Any

from app.scanner.adapters.base import AdapterContext, AdapterResult, LanguageAdapter
from app.scanner.adapters.tree_sitter_common import load_parser, node_text, parse_tree
from app.scanner.models import (
    DetectionMethod,
    IntegrationType,
    ResolutionStatus,
)
from app.scanner.sdk_registry import provider_for_sdk_package_name
from app.scanner.url_resolution import (
    UrlPart,
    UrlResolver,
    env_reference,
    expression,
    literal,
    variable,
)

VERBS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
SDK_CLASS_PROVIDERS = {
    "openai": "openai",
    "stripe": "stripe",
}


def _strip_quotes(text: str) -> str:
    text = text.strip()
    if len(text) >= 2 and text[0] in "\"'`" and text[-1] == text[0]:
        inner = text[1:-1]
        return (
            inner.replace("\\n", "\n")
            .replace("\\'", "'")
            .replace('\\"', '"')
            .replace("\\\\", "\\")
        )
    return text


def text_to_parts(expr: str, constants: dict[str, str]) -> list[UrlPart]:
    """Decompose a JS/TS expression string into URL parts (fallback path)."""
    expr = expr.strip().rstrip(",")
    parts: list[UrlPart] = []
    i = 0
    n = len(expr)
    while i < n:
        ch = expr[i]
        if ch.isspace() or ch == "+":
            i += 1
            continue
        if ch in "\"'":
            j = i + 1
            while j < n and expr[j] != ch:
                if expr[j] == "\\":
                    j += 1
                j += 1
            parts.append(literal(_strip_quotes(expr[i : j + 1])))
            i = j + 1
            continue
        if ch == "`":
            j = i + 1
            buf = ""
            while j < n:
                if expr[j] == "$" and j + 1 < n and expr[j + 1] == "{":
                    if buf:
                        parts.append(literal(buf))
                        buf = ""
                    depth = 1
                    k = j + 2
                    start = k
                    while k < n and depth:
                        if expr[k] == "{":
                            depth += 1
                        elif expr[k] == "}":
                            depth -= 1
                        k += 1
                    inner = expr[start : k - 1].strip()
                    parts.extend(text_to_parts(inner, constants))
                    j = k
                    continue
                if expr[j] == "\\" and j + 1 < n:
                    buf += expr[j + 1]
                    j += 2
                    continue
                if expr[j] == "`":
                    break
                buf += expr[j]
                j += 1
            if buf:
                parts.append(literal(buf))
            i = j + 1
            continue
        match = re.match(r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*", expr[i:])
        if match:
            name = match.group(0)
            if name.startswith(("process.env.", "import.meta.env.")):
                parts.append(env_reference(name.rsplit(".", 1)[-1]))
            else:
                parts.append(variable(name))
            i += len(name)
            continue
        # Opaque chunk up to the next '+' or ',' at top level.
        j = i
        while j < n and expr[j] not in "+,":
            j += 1
        chunk = expr[i:j].strip()
        if chunk:
            parts.append(expression(chunk))
        i = j
    return parts


class _JsVisitor:
    def __init__(
        self, adapter: LanguageAdapter, context: AdapterContext, source: bytes
    ) -> None:
        self.adapter = adapter
        self.context = context
        self.source = source
        self.result = AdapterResult()
        self.constants: dict[str, str] = {}
        self.used_constants: set[str] = set()
        self.url_constants: dict[str, tuple[int, str]] = {}
        self.axios_names: set[str] = {"axios"}
        self.fetch_names: set[str] = {"fetch"}
        self.instances: dict[str, dict[str, Any]] = {}  # var -> {library, base_parts}
        self.sdk_instances: dict[str, Any] = {}
        self.sdk_modules: dict[str, Any] = {}
        self.sdk_class_aliases: dict[str, tuple[Any, str]] = {}
        self.imported_modules: dict[str, str] = {}
        self.exported_names: set[str] = set()
        self.function_parameters: dict[tuple[str | None, str], list[str]] = {}
        self.function_lines: dict[tuple[str | None, str], int] = {}

    # -- node helpers -----------------------------------------------------

    def text(self, node: Any) -> str:
        return node_text(node, self.source)

    def line(self, node: Any) -> int:
        return node.start_point[0] + 1

    def child_by_field(self, node: Any, name: str) -> Any | None:
        try:
            return node.child_by_field_name(name)
        except Exception:  # noqa: BLE001
            return None

    def string_value(self, node: Any) -> str | None:
        if node is None:
            return None
        if node.type == "string":
            frags = [
                self.text(c)
                for c in node.children
                if c.type in {"string_fragment", "string_content"}
            ]
            if frags:
                return "".join(frags)
            return _strip_quotes(self.text(node))
        if node.type == "template_string" and not any(
            c.type == "template_substitution" for c in node.children
        ):
            raw = self.text(node)
            return raw[1:-1] if len(raw) >= 2 else raw
        return None

    def literal_method(self, node: Any | None) -> str | None:
        """HTTP method from a literal/config expression, or ``None``.

        Only plain string literals (or identifiers bound to a literal
        constant) that look like an HTTP verb qualify.  Anything else
        — ternaries (``cond ? "PATCH" : "POST"``), calls, member
        expressions — is left unknown instead of being recorded as
        the raw expression text.
        """
        if node is None:
            return None
        value = self.string_value(node)
        if value is None and node.type == "identifier":
            value = self.constants.get(self.text(node))
        if not value:
            return None
        cleaned = value.strip().strip("\"'").upper()
        return cleaned if re.fullmatch(r"[A-Z]{2,10}", cleaned) else None

    def eval_parts(self, node: Any | None) -> list[UrlPart]:
        if node is None:
            return []
        t = node.type
        if t == "string":
            # Concatenate string_fragment children to preserve escapes minimally.
            frags = [self.text(c) for c in node.children if c.type == "string_fragment"]
            if frags:
                return [literal("".join(frags))]
            return [literal(_strip_quotes(self.text(node)))]
        if t == "template_string":
            parts: list[UrlPart] = []
            for child in node.children:
                if child.type == "string_fragment":
                    parts.append(literal(self.text(child)))
                elif child.type == "template_substitution":
                    for sub in child.children:
                        if sub.type not in {"${", "}"}:
                            parts.extend(self.eval_parts(sub))
                elif child.type in {"template_text", "`"}:
                    continue
            return parts
        if t == "identifier":
            return [variable(self.text(node))]
        if t == "binary_expression":
            op = node.child_by_field_name("operator")
            if op is not None and self.text(op) == "+":
                left = self.child_by_field(node, "left")
                right = self.child_by_field(node, "right")
                return self.eval_parts(left) + self.eval_parts(right)
            return [expression(self.text(node))]
        if t == "member_expression":
            dotted = self.text(node)
            if dotted.startswith(("process.env.", "import.meta.env.")):
                return [env_reference(dotted.rsplit(".", 1)[-1])]
            return [variable(dotted)]
        if t == "parenthesized_expression":
            parts: list[UrlPart] = []
            for child in node.children:
                if child.type not in {"(", ")"}:
                    parts.extend(self.eval_parts(child))
            return parts
        if t == "await_expression":
            for child in node.children:
                if child.type != "await":
                    return self.eval_parts(child)
            return []
        if t == "call_expression":
            func = self.child_by_field(node, "function")
            fname = self.text(func) if func is not None else ""
            args_node = self.child_by_field(node, "arguments")
            args = list(args_node.children)[1:-1] if args_node is not None else []
            if fname in {"String", "encodeURI", "encodeURIComponent"} and args:
                return self.eval_parts(args[0])
            return [expression(self.text(node))]
        if t == "new_expression":
            # new URL(path, base)
            ctor = self.child_by_field(node, "constructor")
            if ctor is not None and self.text(ctor) == "URL":
                args_node = self.child_by_field(node, "arguments")
                args = list(args_node.children)[1:-1] if args_node is not None else []
                parts: list[UrlPart] = []
                for arg in args:
                    parts.extend(self.eval_parts(arg))
                return parts
            return [expression(self.text(node))]
        return [expression(self.text(node))]

    def resolve(self, node: Any | None, base_parts: list[UrlPart] | None = None):
        parts = self.eval_parts(node)
        for part in parts:
            if part.kind == "variable":
                self.used_constants.add(part.value)
                self.used_constants.add(part.value.rsplit(".", 1)[-1])
        return UrlResolver(self.constants).resolve(
            parts,
            original_expression=self.text(node) if node is not None else None,
            base_parts=base_parts,
        )

    def object_pairs(self, node: Any | None) -> dict[str, Any]:
        pairs: dict[str, Any] = {}
        if node is None or node.type != "object":
            return pairs
        for child in node.children:
            if child.type in {"pair", "shorthand_property_identifier"}:
                if child.type == "shorthand_property_identifier":
                    pairs[self.text(child)] = child
                    continue
                key_node = self.child_by_field(child, "key")
                val_node = self.child_by_field(child, "value")
                key = _strip_quotes(self.text(key_node)) if key_node is not None else ""
                if key and val_node is not None:
                    pairs[key] = val_node
        return pairs

    def call_args(self, node: Any) -> list[Any]:
        args_node = self.child_by_field(node, "arguments")
        if args_node is None:
            return []
        return [c for c in args_node.children if c.type not in {"(", ")", ","}]

    def parameter_names(self, node: Any) -> list[str]:
        params = self.child_by_field(node, "parameters")
        if params is None:
            return []
        candidates = [params] if params.type == "identifier" else list(params.children)
        names: list[str] = []
        for candidate in candidates:
            if candidate.type in {"(", ")", ",", "type_annotation"}:
                continue
            name_node = (
                self.child_by_field(candidate, "pattern")
                or self.child_by_field(candidate, "name")
                or candidate
            )
            match = re.match(r"[A-Za-z_$][\w$]*", self.text(name_node).strip())
            if match:
                names.append(match.group(0))
        return names

    # -- imports ------------------------------------------------------------

    def handle_import(self, node: Any) -> None:
        source_node = None
        for child in node.children:
            if child.type == "string":
                source_node = child
        specifier = self.string_value(source_node) if source_node is not None else None
        if specifier is None:
            raw = self.text(source_node) if source_node is not None else ""
            specifier = _strip_quotes(raw)
        line = self.line(node)
        self.result.imports.append(specifier)
        provider = provider_for_sdk_package_name(specifier)
        # Import clause specifiers.
        clause = None
        for child in node.children:
            if child.type == "import_clause":
                clause = child
        local_names: list[tuple[str, str | None]] = []  # (local, imported|None=default)
        if clause is not None:
            for child in clause.children:
                if child.type == "identifier":
                    local_names.append((self.text(child), None))
                elif child.type == "namespace_import":
                    for namespace_child in child.children:
                        if namespace_child.type == "identifier":
                            local_names.append((self.text(namespace_child), "*"))
                elif child.type == "named_imports":
                    for pair in child.children:
                        if pair.type == "import_specifier":
                            name_node = self.child_by_field(pair, "name")
                            alias_node = self.child_by_field(pair, "alias")
                            imported_name = (
                                self.text(name_node) if name_node is not None else ""
                            )
                            local = (
                                self.text(alias_node)
                                if alias_node is not None
                                else imported_name
                            )
                            if local:
                                local_names.append((local, imported_name or None))
        for local, imported in local_names:
            self.imported_modules[local] = specifier
            self.result.module_imports[local] = {
                "module": specifier,
                "name": imported or "default",
            }
            base = specifier.rsplit("/", 1)[-1]
            if base in {"axios"} or specifier == "axios":
                self.axios_names.add(local)
            elif base in {"node-fetch", "node_fetch"} or specifier == "node-fetch":
                self.fetch_names.add(local)
            elif base in {"got"}:
                self.instances.setdefault(local, {"library": "got", "base_parts": None})
            elif base in {"ky"}:
                self.instances.setdefault(local, {"library": "ky", "base_parts": None})
            if provider is not None:
                if imported is None:
                    self.sdk_modules[local] = (provider, specifier)
                else:
                    self.sdk_class_aliases[local] = (provider, specifier)
                    self.sdk_instances.setdefault(local, (provider, specifier))
                self.result.findings.append(
                    self.adapter.sdk_finding(
                        self.context,
                        provider,
                        line_number=line,
                        sdk_package=specifier,
                        confidence=0.6,
                        evidence={
                            "pattern": self.text(node),
                            "sdk_usage_level": "imported",
                        },
                    )
                )
        if provider is not None and not local_names:
            self.result.findings.append(
                self.adapter.sdk_finding(
                    self.context,
                    provider,
                    line_number=line,
                    sdk_package=specifier,
                    confidence=0.6,
                    evidence={
                        "pattern": self.text(node),
                        "sdk_usage_level": "imported",
                    },
                )
            )

    # -- assignments ------------------------------------------------------------

    def emit_unused_url_constants(self) -> None:
        lines = self.context.source_text.splitlines()
        for name, (lineno, text) in self.url_constants.items():
            if name in self.used_constants:
                continue
            line_text = lines[lineno - 1] if 0 < lineno <= len(lines) else ""
            resolved = UrlResolver(self.constants).resolve_text(text)
            self.result.findings.append(
                self.adapter.make_finding(
                    self.context,
                    integration_type=IntegrationType.CONFIGURATION,
                    line_number=lineno,
                    detection_method=DetectionMethod.TREE_SITTER,
                    resolution_status=ResolutionStatus.INFERRED,
                    confidence=0.6,
                    url=resolved.url,
                    url_template=resolved.url_template,
                    original_expression=line_text.strip(),
                    evidence={
                        "pattern": line_text.strip(),
                        "variable_name": name,
                        "resolution_reason": "URL constant defined but not consumed by a detected HTTP call in this file",
                    },
                )
            )

    def track_value(
        self, name: str, value_node: Any, func_name: str | None, cls_name: str | None
    ) -> None:
        """Track one variable assignment (declarator or assignment)."""
        if value_node is None:
            return
        node = value_node
        # Unwrap await.
        while node is not None and node.type == "await_expression":
            nxt = [c for c in node.children if c.type != "await"]
            node = nxt[0] if nxt else None
        if node is None:
            return
        line = self.line(value_node)

        # require("pkg")
        if node.type == "call_expression":
            func = self.child_by_field(node, "function")
            fname = self.text(func) if func is not None else ""
            args = self.call_args(node)
            if fname == "require" and args:
                specifier = self.string_value(args[0]) or _strip_quotes(
                    self.text(args[0])
                )
                self.result.imports.append(specifier)
                self.imported_modules[name] = specifier
                self.result.module_imports[name] = {
                    "module": specifier,
                    "name": "default",
                }
                if specifier == "axios":
                    self.axios_names.add(name)
                elif specifier == "node-fetch":
                    self.fetch_names.add(name)
                elif specifier in {"got", "ky"}:
                    self.instances[name] = {"library": specifier, "base_parts": None}
                provider = provider_for_sdk_package_name(specifier)
                if provider is not None:
                    self.sdk_modules[name] = (provider, specifier)
                    self.sdk_class_aliases[name] = (provider, specifier)
                    self.result.findings.append(
                        self.adapter.sdk_finding(
                            self.context,
                            provider,
                            line_number=line,
                            sdk_package=specifier,
                            confidence=0.6,
                            function_name=func_name,
                            class_name=cls_name,
                            evidence={
                                "pattern": self.text(value_node),
                                "sdk_usage_level": "imported",
                            },
                        )
                    )
                return
            # axios.create({baseURL}) / got.extend / ky.create
            handled = self.handle_create_call(name, node, func_name, cls_name)
            if handled:
                return
            sdk_factory = self.sdk_class_aliases.get(fname)
            if sdk_factory is not None:
                provider, package = sdk_factory
                self.sdk_instances[name] = (provider, package)
                self.result.findings.append(
                    self.adapter.sdk_finding(
                        self.context,
                        provider,
                        line_number=line,
                        sdk_package=package,
                        confidence=0.8,
                        function_name=func_name,
                        class_name=cls_name,
                        evidence={
                            "pattern": self.text(value_node),
                            "sdk_usage_level": "initialized",
                        },
                    )
                )
                return

        # new OpenAI(...) / new Stripe(...)
        if node.type == "new_expression":
            ctor = self.child_by_field(node, "constructor")
            ctor_name = self.text(ctor) if ctor is not None else ""
            provider = None
            package = None
            if ctor_name in self.sdk_class_aliases:
                provider, package = self.sdk_class_aliases[ctor_name]
            elif ctor_name.lower() in SDK_CLASS_PROVIDERS:
                provider = provider_for_sdk_package_name(ctor_name)
                package = ctor_name.lower()
            if provider is not None:
                self.sdk_instances[name] = (provider, package)
                self.result.findings.append(
                    self.adapter.sdk_finding(
                        self.context,
                        provider,
                        line_number=line,
                        sdk_package=package,
                        confidence=0.8,
                        function_name=func_name,
                        class_name=cls_name,
                        evidence={
                            "pattern": self.text(value_node),
                            "sdk_usage_level": "instantiated",
                        },
                    )
                )
                return

        # Ternary of same-origin paths, e.g.
        # `const url = editing ? `/api/items/${id}` : "/api/items"`.
        # Track the first branch's template so downstream calls
        # resolve as same-origin (and are classified in-house).
        if node.type in {"conditional_expression", "ternary_expression"}:
            branch_templates: list[str] = []
            for field in ("consequence", "alternative", "consequent", "alternate"):
                branch = self.child_by_field(node, field)
                if branch is None:
                    continue
                branch_parts = self.eval_parts(branch)
                for part in branch_parts:
                    if part.kind == "variable":
                        self.used_constants.add(part.value)
                resolved_branch = UrlResolver(self.constants).resolve(
                    branch_parts, original_expression=self.text(branch)
                )
                template = resolved_branch.url or resolved_branch.url_template
                if template:
                    branch_templates.append(template)
            if branch_templates and all(
                template.startswith("/") for template in branch_templates
            ):
                self.constants[name] = branch_templates[0]
                self.result.constants[name] = branch_templates[0]
            return

        # String / template / concatenation constants.
        parts = self.eval_parts(node)
        # Env-derived values keep their provenance as a ${VAR} template
        # (e.g. `const url = process.env.SUPABASE_URL` →
        # fetch(`${url}/rest/v1/...`) resolves to
        # `${SUPABASE_URL}/rest/v1/...`), so classification can tell a
        # configured service URL from an anonymous placeholder.  The
        # env *value* is never read.
        if (
            parts
            and all(p.kind in {"literal", "variable", "env"} for p in parts)
            and any(p.kind == "env" for p in parts)
        ):
            env_resolved = UrlResolver(self.constants).resolve(
                parts, original_expression=self.text(node)
            )
            env_value = env_resolved.url or env_resolved.url_template
            if env_value:
                self.constants[name] = env_value
                self.result.constants[name] = env_value
            return
        if parts and all(p.kind in {"literal", "variable"} for p in parts):
            resolved = UrlResolver(self.constants).resolve(
                parts, original_expression=self.text(node)
            )
            value_text = resolved.url or resolved.url_template
            if value_text:
                self.constants[name] = value_text
                self.result.constants[name] = value_text
                if resolved.is_absolute:
                    self.url_constants[name] = (line, resolved.url or value_text)
                return
        # Alias: const client = axios / const api = someInstance
        if node.type == "identifier":
            src = self.text(node)
            if src in self.axios_names:
                self.axios_names.add(name)
            if src in self.instances:
                self.instances[name] = dict(self.instances[src])
            if src in self.sdk_instances:
                self.sdk_instances[name] = self.sdk_instances[src]

    def handle_create_call(
        self, var_name: str, node: Any, func_name: str | None, cls_name: str | None
    ) -> bool:
        func = self.child_by_field(node, "function")
        if func is None or func.type != "member_expression":
            return False
        obj_node = self.child_by_field(func, "object")
        prop_node = self.child_by_field(func, "property")
        obj_name = self.text(obj_node) if obj_node is not None else ""
        prop = self.text(prop_node) if prop_node is not None else ""
        is_axios_create = obj_name in self.axios_names and prop == "create"
        is_got_extend = (
            prop == "extend"
            and obj_name in self.instances
            and self.instances[obj_name].get("library") == "got"
        )
        if not (is_axios_create or is_got_extend):
            return False
        args = self.call_args(node)
        base_parts: list[UrlPart] | None = None
        library = "axios" if is_axios_create else "got"
        if args:
            pairs = self.object_pairs(args[0])
            for key in ("baseURL", "baseUrl", "base_url", "prefixUrl", "prefix_url"):
                if key in pairs:
                    base_parts = self.eval_parts(pairs[key])
                    break
        self.instances[var_name] = {
            "library": library,
            "base_parts": base_parts,
            "line_number": self.line(node),
        }
        if base_parts:
            resolved = UrlResolver(self.constants).resolve(
                base_parts, original_expression=self.text(node)
            )
            for part in base_parts:
                if part.kind == "variable":
                    self.used_constants.add(part.value)
            status = (
                ResolutionStatus.CONFIRMED
                if resolved.resolution_status == "confirmed"
                else ResolutionStatus.INFERRED
                if resolved.resolution_status == "inferred"
                else ResolutionStatus.UNRESOLVED
            )
            self.result.findings.append(
                self.adapter.make_finding(
                    self.context,
                    integration_type=IntegrationType.CONFIGURATION,
                    line_number=self.line(node),
                    detection_method=DetectionMethod.TREE_SITTER,
                    resolution_status=status,
                    confidence=resolved.confidence,
                    url=resolved.url,
                    url_template=resolved.url_template,
                    original_expression=resolved.original_expression,
                    http_client_library=library,
                    function_name=func_name,
                    class_name=cls_name,
                    evidence={
                        "pattern": self.text(node),
                        "client_initialization": True,
                        "base_url_variable": var_name,
                        "resolution_reason": resolved.reason,
                    },
                )
            )
        elif args:
            # create() without a statically known base URL: still an
            # axios instance worth tracking for unresolved endpoints.
            pass
        else:
            self.instances[var_name] = {"library": library, "base_parts": None}
        return True

    # -- calls ------------------------------------------------------------

    def emit_http(self, node, resolved, method, library, func_name, cls_name, pattern):
        finding = self.adapter.finding_from_resolved(
            self.context,
            resolved,
            line_number=self.line(node),
            end_line_number=node.end_point[0] + 1,
            http_method=method,
            http_client_library=library,
            function_name=func_name,
            class_name=cls_name,
            evidence={"pattern": pattern, "code": self.text(node)},
            detection_method=DetectionMethod.TREE_SITTER,
        )
        self.result.findings.append(finding)

    def handle_call(
        self, node: Any, func_name: str | None, cls_name: str | None
    ) -> bool:
        func = self.child_by_field(node, "function")
        if func is None:
            return False
        args = self.call_args(node)
        pattern = self.text(node)

        # Chained creation: axios.create({...}).get(url)
        if func.type == "member_expression":
            obj_node = self.child_by_field(func, "object")
            prop_node = self.child_by_field(func, "property")
            prop = self.text(prop_node) if prop_node is not None else ""
            if obj_node is not None and obj_node.type == "call_expression":
                inner_func = self.child_by_field(obj_node, "function")
                inner_obj = (
                    self.child_by_field(inner_func, "object")
                    if inner_func is not None
                    else None
                )
                inner_obj_name = self.text(inner_obj) if inner_obj is not None else ""
                if inner_obj_name in self.axios_names and prop.upper() in VERBS:
                    inner_args = self.call_args(obj_node)
                    base_parts = None
                    if inner_args:
                        pairs = self.object_pairs(inner_args[0])
                        for key in ("baseURL", "baseUrl", "base_url"):
                            if key in pairs:
                                base_parts = self.eval_parts(pairs[key])
                                break
                    resolved = self.resolve(
                        args[0] if args else None, base_parts=base_parts
                    )
                    self.emit_http(
                        node,
                        resolved,
                        prop.upper(),
                        "axios",
                        func_name,
                        cls_name,
                        pattern,
                    )
                    return True

            obj_name = self.text(obj_node) if obj_node is not None else ""
            root = obj_name.split(".")[0] if obj_name else ""

            # SDK operation on an instance/module: client.chat.completions.create(...)
            chain = self.text(func)
            chain_parts = [p.strip() for p in chain.split(".") if p.strip()]
            if root in self.sdk_instances and len(chain_parts) >= 2:
                provider, package = self.sdk_instances[root]
                operation = ".".join(chain_parts[1:])
                self.result.findings.append(
                    self.adapter.sdk_finding(
                        self.context,
                        provider,
                        line_number=self.line(node),
                        sdk_package=package,
                        operation=operation,
                        confidence=0.85,
                        function_name=func_name,
                        class_name=cls_name,
                        evidence={"pattern": pattern, "sdk_usage_level": "operation"},
                    )
                )
                return True
            if root in self.sdk_modules and len(chain_parts) >= 2:
                provider, package = self.sdk_modules[root]
                operation = ".".join(chain_parts[1:])
                self.result.findings.append(
                    self.adapter.sdk_finding(
                        self.context,
                        provider,
                        line_number=self.line(node),
                        sdk_package=package,
                        operation=operation,
                        confidence=0.8,
                        function_name=func_name,
                        class_name=cls_name,
                        evidence={"pattern": pattern, "sdk_usage_level": "operation"},
                    )
                )
                return True

            # Verb calls on axios / instances / got / ky / http(s)
            verb = prop.upper()
            library = None
            base_parts = None
            if obj_name in self.axios_names:
                library = "axios"
            elif obj_name in self.instances:
                library = self.instances[obj_name].get("library")
                base_parts = self.instances[obj_name].get("base_parts")
            elif "" in self.instances and obj_name.split(".")[0] in self.instances:
                inst = self.instances[obj_name.split(".")[0]]
                library = inst.get("library")
                base_parts = inst.get("base_parts")
            elif obj_name in {"http", "https"}:
                library = obj_name
            elif root in self.instances:
                inst = self.instances[root]
                library = inst.get("library")
                base_parts = inst.get("base_parts")
                # e.g. api.client.get(...) - unusual, only for verbs.
                if verb not in VERBS and prop not in {"request"}:
                    library = None
            if library is not None:
                if verb in VERBS:
                    resolved = self.resolve(
                        args[0] if args else None, base_parts=base_parts
                    )
                    self.emit_http(
                        node, resolved, verb, library, func_name, cls_name, pattern
                    )
                    return True
                if prop == "request":
                    return self.handle_request_config(
                        node, args, library, base_parts, func_name, cls_name
                    )
                if prop == "create" and obj_name in self.axios_names:
                    return False  # handled in assignment tracking
            return False

        if func.type == "identifier":
            name = self.text(func)
            root = name
            if root in self.sdk_instances:
                # sdkInstance(...) callable form is rare; ignore.
                return False
            if name in self.fetch_names:
                method = "GET"
                if len(args) >= 2:
                    pairs = self.object_pairs(args[1])
                    if "method" in pairs:
                        # Explicit but non-literal method (e.g. a
                        # ternary): unknown, not fetch's GET default.
                        method = self.literal_method(pairs["method"])
                resolved = self.resolve(args[0] if args else None)
                self.emit_http(
                    node, resolved, method, "fetch", func_name, cls_name, pattern
                )
                return True
            if name in self.axios_names and args:
                return self.handle_request_config(
                    node, args, "axios", None, func_name, cls_name, callable_form=True
                )
            if name in self.instances:
                inst = self.instances[name]
                return self.handle_request_config(
                    node,
                    args,
                    inst.get("library") or "http",
                    inst.get("base_parts"),
                    func_name,
                    cls_name,
                    callable_form=True,
                )
            if name in {"got", "ky"}:
                resolved = self.resolve(args[0] if args else None)
                self.emit_http(
                    node, resolved, "GET", name, func_name, cls_name, pattern
                )
                return True
        return False

    def handle_request_config(
        self, node, args, library, base_parts, func_name, cls_name, callable_form=False
    ) -> bool:
        if not args:
            return False
        first = args[0]
        if first.type == "object":
            pairs = self.object_pairs(first)
            method = None
            if "method" in pairs:
                method = self.literal_method(pairs["method"])
            url_node = pairs.get("url") or pairs.get("uri")
            cfg_base = base_parts
            if "baseURL" in pairs:
                cfg_base = self.eval_parts(pairs["baseURL"])
            resolved = self.resolve(url_node, base_parts=cfg_base)
            self.emit_http(
                node, resolved, method, library, func_name, cls_name, self.text(node)
            )
            return True
        if callable_form:
            resolved = self.resolve(first, base_parts=base_parts)
            self.emit_http(
                node, resolved, "GET", library, func_name, cls_name, self.text(node)
            )
            return True
        # request(url, options) style
        method = None
        if len(args) >= 2 and args[1].type == "object":
            pairs = self.object_pairs(args[1])
            if "method" in pairs:
                method = self.literal_method(pairs["method"])
        resolved = self.resolve(first, base_parts=base_parts)
        self.emit_http(
            node, resolved, method, library, func_name, cls_name, self.text(node)
        )
        return True

    def handle_new(
        self, node: Any, func_name: str | None, cls_name: str | None
    ) -> bool:
        ctor = self.child_by_field(node, "constructor")
        ctor_name = self.text(ctor) if ctor is not None else ""
        provider = None
        package = None
        if ctor_name in self.sdk_class_aliases:
            provider, package = self.sdk_class_aliases[ctor_name]
        elif ctor_name.lower() in SDK_CLASS_PROVIDERS:
            provider = provider_for_sdk_package_name(ctor_name)
            package = ctor_name.lower()
        if provider is None:
            return False
        self.result.findings.append(
            self.adapter.sdk_finding(
                self.context,
                provider,
                line_number=self.line(node),
                sdk_package=package,
                confidence=0.8,
                function_name=func_name,
                class_name=cls_name,
                evidence={
                    "pattern": self.text(node),
                    "sdk_usage_level": "instantiated",
                },
            )
        )
        return True

    # -- traversal -------------------------------------------------------------

    def visit(
        self,
        node: Any,
        func_name: str | None = None,
        cls_name: str | None = None,
        suggested_name: str | None = None,
    ) -> None:
        t = node.type
        if t == "import_statement":
            self.handle_import(node)
            return
        if t == "export_statement":
            for child in node.children:
                if child.type not in {"export", "default"}:
                    if child.type in {"lexical_declaration", "variable_declaration"}:
                        for declaration in child.children:
                            if declaration.type != "variable_declarator":
                                continue
                            name_node = self.child_by_field(declaration, "name")
                            if name_node is not None and name_node.type == "identifier":
                                self.exported_names.add(self.text(name_node))
                    elif child.type in {
                        "function_declaration",
                        "class_declaration",
                        "generator_function_declaration",
                    }:
                        name_node = self.child_by_field(child, "name")
                        if name_node is not None:
                            self.exported_names.add(self.text(name_node))
                    elif child.type == "export_clause":
                        for specifier in child.children:
                            if specifier.type != "export_specifier":
                                continue
                            name_node = self.child_by_field(specifier, "name")
                            alias_node = self.child_by_field(specifier, "alias")
                            exported = (
                                self.text(alias_node)
                                if alias_node is not None
                                else self.text(name_node)
                                if name_node is not None
                                else ""
                            )
                            if exported:
                                self.exported_names.add(exported)
                    self.visit(child, func_name, cls_name, suggested_name)
            return
        if t == "class_declaration":
            name_node = self.child_by_field(node, "name")
            new_cls = self.text(name_node) if name_node is not None else cls_name
            for child in node.children:
                if child is not name_node:
                    self.visit(child, func_name, new_cls)
            return
        if t in {
            "function_declaration",
            "method_definition",
            "generator_function_declaration",
        }:
            name_node = self.child_by_field(node, "name")
            new_func = (
                self.text(name_node)
                if name_node is not None
                else suggested_name or func_name
            )
            if new_func:
                key = (cls_name, new_func)
                names = self.parameter_names(node)
                if names or key not in self.function_parameters:
                    self.function_parameters[key] = names
                    self.function_lines[key] = self.line(node)
            for child in node.children:
                if child is not name_node:
                    self.visit(child, new_func, cls_name)
            return
        if t in {"arrow_function", "function_expression", "function"}:
            new_func = suggested_name or func_name
            if new_func:
                key = (cls_name, new_func)
                names = self.parameter_names(node)
                if names or key not in self.function_parameters:
                    self.function_parameters[key] = names
                    self.function_lines[key] = self.line(node)
            for child in node.children:
                self.visit(child, new_func, cls_name)
            return
        if t == "variable_declarator":
            name_node = self.child_by_field(node, "name")
            value_node = self.child_by_field(node, "value")
            var_name = self.text(name_node) if name_node is not None else ""
            # Destructured CommonJS require: const { client } = require('./http-client')
            if (
                name_node is not None
                and name_node.type == "object_pattern"
                and value_node is not None
                and value_node.type == "call_expression"
            ):
                func = self.child_by_field(value_node, "function")
                fname = self.text(func) if func is not None else ""
                args = self.call_args(value_node)
                if fname == "require" and args:
                    specifier = self.string_value(args[0]) or _strip_quotes(
                        self.text(args[0])
                    )
                    self.result.imports.append(specifier)
                    for child in name_node.children:
                        local = imported = None
                        if child.type in {
                            "shorthand_property_identifier",
                            "shorthand_property_identifier_pattern",
                        }:
                            local = imported = self.text(child)
                        elif child.type == "pair":
                            key_node = self.child_by_field(child, "key")
                            value_child = self.child_by_field(child, "value")
                            imported = self.text(key_node) if key_node is not None else None
                            local = (
                                self.text(value_child)
                                if value_child is not None and value_child.type == "identifier"
                                else None
                            )
                        if local:
                            self.imported_modules[local] = specifier
                            self.result.module_imports[local] = {
                                "module": specifier,
                                "name": imported or local,
                            }
                    return
            if (
                value_node is not None
                and var_name
                and name_node is not None
                and name_node.type == "identifier"
            ):
                self.track_value(var_name, value_node, func_name, cls_name)
                # Visit value for nested calls, except handled creations/instantiations
                # where re-visiting would duplicate SDK findings.  Nested http
                # calls inside initializers are still visited via flag check.
                if value_node.type in {
                    "arrow_function",
                    "function_expression",
                    "function",
                }:
                    self.visit(value_node, func_name, cls_name, suggested_name=var_name)
                elif value_node.type in {
                    "call_expression",
                    "new_expression",
                    "await_expression",
                }:
                    self.visit(value_node, func_name, cls_name)
                return
            for child in node.children:
                self.visit(child, func_name, cls_name)
            return
        if t == "assignment_expression":
            left = self.child_by_field(node, "left")
            right = self.child_by_field(node, "right")
            operator = self.child_by_field(node, "operator")
            # CommonJS exports: module.exports = { client } / exports.foo = …
            # (No operator check: the "=" token carries no field name in
            # the JS grammar, so child_by_field("operator") is None.)
            if left is not None and right is not None:
                left_text = self.text(left)
                if left_text == "module.exports" and right.type == "object":
                    for child in right.children:
                        if child.type == "shorthand_property_identifier":
                            self.exported_names.add(self.text(child))
                        elif child.type == "pair":
                            value_child = self.child_by_field(child, "value")
                            if value_child is not None and value_child.type == "identifier":
                                self.exported_names.add(self.text(value_child))
                elif left_text.startswith(("module.exports.", "exports.")):
                    exported_name = left_text.rsplit(".", 1)[-1]
                    if re.fullmatch(r"[A-Za-z_$][\w$]*", exported_name or ""):
                        self.exported_names.add(exported_name)
            if (
                left is not None
                and right is not None
                and operator is not None
                and self.text(operator) == "="
                and left.type == "identifier"
            ):
                self.track_value(self.text(left), right, func_name, cls_name)
                if right.type not in {
                    "call_expression",
                    "new_expression",
                    "await_expression",
                    "object",
                }:
                    self.visit(right, func_name, cls_name)
                return
            for child in node.children:
                self.visit(child, func_name, cls_name)
            return
        if t == "call_expression":
            handled = self.handle_call(node, func_name, cls_name)
            # Always visit arguments for nested calls; never re-visit self.
            args_node = self.child_by_field(node, "arguments")
            if args_node is not None:
                for child in args_node.children:
                    if child.type not in {"(", ")", ","}:
                        self.visit(child, func_name, cls_name)
            if not handled:
                func_node = self.child_by_field(node, "function")
                if func_node is not None and func_node.type == "member_expression":
                    obj_node = self.child_by_field(func_node, "object")
                    if obj_node is not None and obj_node.type in {
                        "call_expression",
                        "new_expression",
                    }:
                        self.visit(obj_node, func_name, cls_name)
            return
        if t == "new_expression":
            self.handle_new(node, func_name, cls_name)
            args_node = self.child_by_field(node, "arguments")
            if args_node is not None:
                for child in args_node.children:
                    if child.type not in {"(", ")", ","}:
                        self.visit(child, func_name, cls_name)
            return
        for child in node.children:
            self.visit(child, func_name, cls_name, suggested_name)

    def run(self, root: Any) -> AdapterResult:
        self.visit(root)
        self.result.exports.update(self.exported_names)
        for name, instance in self.instances.items():
            base_parts = instance.get("base_parts")
            base = None
            if base_parts:
                resolved = UrlResolver(self.constants).resolve(base_parts)
                base = resolved.url or resolved.url_template
            self.result.http_instances[name] = {
                "library": instance.get("library") or "http",
                "base_url": base,
                "line_number": instance.get("line_number"),
                "exported": name in self.exported_names,
            }
        for finding in self.result.findings:
            if (
                finding.integration_type != IntegrationType.DIRECT_HTTP
                or not finding.function_name
                or finding.class_name
            ):
                continue
            parameters = self.function_parameters.get(
                (None, finding.function_name), []
            )
            expression_text = (finding.original_expression or "").strip()
            if expression_text not in parameters:
                continue
            self.result.wrapper_functions[finding.function_name] = {
                "library": finding.http_client_library or "http",
                "method": finding.http_method,
                "parameter_name": expression_text,
                "url_param_index": parameters.index(expression_text),
                "url_template": finding.url_template,
                "definition_line": self.function_lines.get(
                    (None, finding.function_name), finding.line_number
                ),
                "request_line": finding.line_number,
                "exported": finding.function_name in self.exported_names,
            }
        self.emit_unused_url_constants()
        return self.result


def _fallback_scan(adapter: LanguageAdapter, context: AdapterContext) -> AdapterResult:
    """Line-based JS/TS fallback used when Tree-sitter is unavailable."""
    result = AdapterResult()
    constants: dict[str, str] = {}
    instances: dict[str, tuple[str, list[UrlPart] | None]] = {}
    axios_names = {"axios"}
    lines = context.source_text.splitlines()
    func_name: str | None = None
    for idx, raw in enumerate(lines, start=1):
        line = raw.strip()
        fm = re.search(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(", line) or re.search(
            r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:async\s*)?\(", line
        )
        if fm:
            func_name = fm.group(1)
        cm = re.search(r"\bclass\s+([A-Za-z_$][\w$]*)", line)
        cls_name = cm.group(1) if cm else None
        # imports / requires
        im = re.search(
            r"import\s+([A-Za-z_$][\w$]*)\s+from\s+[\"']([^\"']+)[\"']", line
        )
        if im:
            result.imports.append(im.group(2))
            if im.group(2) == "axios":
                axios_names.add(im.group(1))
            provider = provider_for_sdk_package_name(im.group(2))
            if provider is not None:
                result.findings.append(
                    adapter.sdk_finding(
                        context,
                        provider,
                        line_number=idx,
                        sdk_package=im.group(2),
                        confidence=0.6,
                        function_name=func_name,
                        class_name=cls_name,
                        evidence={"pattern": line, "sdk_usage_level": "imported"},
                    )
                )
        # constants
        vm = re.search(
            r"(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*([^;]+);?\s*$", line
        )
        if vm:
            name, expr = vm.group(1), vm.group(2).strip()
            ax_name = next(
                (a for a in axios_names if re.search(rf"\b{a}\.create\s*\(", expr)),
                None,
            )
            if ax_name:
                cm2 = re.search(r"baseURL\s*:\s*([^,}]+)", expr)
                parts = text_to_parts(cm2.group(1), constants) if cm2 else None
                instances[name] = ("axios", parts)
                if parts:
                    resolved = UrlResolver(constants).resolve(
                        parts, original_expression=line
                    )
                    result.findings.append(
                        adapter.make_finding(
                            context,
                            integration_type=IntegrationType.CONFIGURATION,
                            line_number=idx,
                            detection_method=DetectionMethod.URL_EXTRACTION,
                            resolution_status=ResolutionStatus.CONFIRMED
                            if resolved.resolution_status == "confirmed"
                            else ResolutionStatus.INFERRED
                            if resolved.resolution_status == "inferred"
                            else ResolutionStatus.UNRESOLVED,
                            confidence=resolved.confidence,
                            url=resolved.url,
                            url_template=resolved.url_template,
                            original_expression=line,
                            http_client_library="axios",
                            function_name=func_name,
                            class_name=cls_name,
                            evidence={
                                "pattern": line,
                                "client_initialization": True,
                                "resolution_reason": resolved.reason,
                            },
                        )
                    )
            else:
                parts = text_to_parts(expr, constants)
                resolved = UrlResolver(constants).resolve(
                    parts, original_expression=expr
                )
                val = resolved.url or resolved.url_template
                if val and not expr.startswith(("await ", "new ", "axios")):
                    constants[name] = val
                    result.constants[name] = val
        # calls
        for pattern_regex, library, fixed_method in (
            (r"\bfetch\s*\(\s*([^,)]+(?:\([^)]*\))?[^,)]*)", "fetch", None),
            (
                r"\baxios\.(get|post|put|patch|delete|head|options)\s*\(\s*([^,)]+)",
                "axios",
                "group1",
            ),
            (r"\bgot\.(get|post|put|patch|delete)\s*\(\s*([^,)]+)", "got", "group1"),
            (r"\bky\.(get|post|put|patch|delete)\s*\(\s*([^,)]+)", "ky", "group1"),
        ):
            m = re.search(pattern_regex, line)
            if m:
                if fixed_method == "group1":
                    method, expr = m.group(1).upper(), m.group(2)
                else:
                    method, expr = "GET", m.group(1)
                    mm = re.search(r"method\s*:\s*[\"'](\w+)[\"']", line)
                    if mm:
                        method = mm.group(1).upper()
                parts = text_to_parts(expr.strip(), constants)
                resolved = UrlResolver(constants).resolve(
                    parts, original_expression=expr.strip()
                )
                result.findings.append(
                    adapter.finding_from_resolved(
                        context,
                        resolved,
                        line_number=idx,
                        http_method=method,
                        http_client_library=library,
                        function_name=func_name,
                        class_name=cls_name,
                        evidence={"pattern": line},
                        detection_method=DetectionMethod.URL_EXTRACTION,
                    )
                )
        for inst_name, (library, base_parts) in instances.items():
            m = re.search(
                rf"\b{re.escape(inst_name)}\.(get|post|put|patch|delete|head|options|request)\s*\(\s*([^,)]+)",
                line,
            )
            if m:
                parts = text_to_parts(m.group(2).strip(), constants)
                resolved = UrlResolver(constants).resolve(
                    parts, original_expression=m.group(2).strip(), base_parts=base_parts
                )
                result.findings.append(
                    adapter.finding_from_resolved(
                        context,
                        resolved,
                        line_number=idx,
                        http_method=m.group(1).upper()
                        if m.group(1) != "request"
                        else None,
                        http_client_library=library,
                        function_name=func_name,
                        class_name=cls_name,
                        evidence={"pattern": line},
                        detection_method=DetectionMethod.URL_EXTRACTION,
                    )
                )
        # SDK instantiations (simple)
        sm = re.search(r"new\s+(OpenAI|Stripe)\s*\(", line)
        if sm:
            provider = provider_for_sdk_package_name(sm.group(1))
            if provider is not None:
                result.findings.append(
                    adapter.sdk_finding(
                        context,
                        provider,
                        line_number=idx,
                        sdk_package=sm.group(1).lower(),
                        confidence=0.75,
                        function_name=func_name,
                        class_name=cls_name,
                        evidence={"pattern": line, "sdk_usage_level": "instantiated"},
                    )
                )
    return result


class JavaScriptAdapter(LanguageAdapter):
    """JavaScript adapter (Tree-sitter grammar, text fallback)."""

    language = "javascript"
    detection_method = DetectionMethod.TREE_SITTER

    def supports(self, language: str) -> bool:
        return language == "javascript"

    def scan(self, context: AdapterContext) -> AdapterResult:
        return _scan_js_like(self, context, "javascript")


class TypeScriptAdapter(LanguageAdapter):
    """TypeScript adapter (Tree-sitter grammar, text fallback)."""

    language = "typescript"
    detection_method = DetectionMethod.TREE_SITTER

    def supports(self, language: str) -> bool:
        return language == "typescript"

    def scan(self, context: AdapterContext) -> AdapterResult:
        grammar = (
            "tsx" if context.relative_path.lower().endswith(".tsx") else "typescript"
        )
        return _scan_js_like(self, context, grammar)


def _scan_js_like(
    adapter: LanguageAdapter, context: AdapterContext, grammar: str
) -> AdapterResult:
    source = context.source_text.encode("utf-8", errors="replace")
    parser = load_parser(grammar)
    if parser is None:
        return _fallback_scan(adapter, context)
    tree = parse_tree(parser, source)
    if tree is None or tree.root_node is None:
        return _fallback_scan(adapter, context)
    visitor = _JsVisitor(adapter, context, source)
    return visitor.run(tree.root_node)
