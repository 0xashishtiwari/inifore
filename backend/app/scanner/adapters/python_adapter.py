"""Python adapter built on the stdlib ``ast`` module.

Detects requests/httpx/aiohttp/urllib calls (including aliased and
from-imported forms), simple constant/f-string/concatenation URL
resolution, session/client instances with ``base_url``, and SDK
imports/instantiations/operations for registry providers.  Repository
code is parsed, never executed.
"""

from __future__ import annotations

import ast
from typing import Any

from app.scanner.adapters.base import AdapterContext, AdapterResult, LanguageAdapter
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

HTTP_METHODS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}
KNOWN_MODULES = {"requests", "httpx", "aiohttp", "urllib"}
CLIENT_CLASSES = {
    ("httpx", "Client"): "httpx",
    ("httpx", "AsyncClient"): "httpx",
    ("requests", "Session"): "requests",
    ("aiohttp", "ClientSession"): "aiohttp",
}


def _dotted(node: ast.AST) -> str:
    parts: list[str] = []
    current: ast.AST | None = node
    while isinstance(current, ast.Attribute):
        parts.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        parts.append(current.id)
        return ".".join(reversed(parts))
    return ""


def _const_str(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


class _PythonVisitor(ast.NodeVisitor):
    def __init__(self, context: AdapterContext) -> None:
        self.context = context
        self.result = AdapterResult()
        self.module_aliases: dict[str, str] = {}  # local name -> real module
        self.func_aliases: dict[str, tuple[str, str]] = {}  # local -> (module, attr)
        self.class_aliases: dict[str, tuple[str, str]] = {}
        self.instances: dict[
            str, dict[str, Any]
        ] = {}  # var -> {library, base_parts,...}
        self.sdk_instances: dict[str, Any] = {}  # var -> ProviderDef/package
        self.sdk_modules: dict[str, Any] = {}  # local module name -> ProviderDef
        self.constants: dict[str, str] = {}
        self.dict_constants: dict[str, dict[str, str]] = {}
        self.list_constants: dict[str, list[str | None]] = {}
        self.scope_stack: list[tuple[str | None, str | None]] = [(None, None)]
        self.used_constants: set[str] = set()
        self.url_constant_lines: dict[str, tuple[int, str]] = {}
        self.function_parameters: dict[tuple[str | None, str], list[str]] = {}
        self.function_lines: dict[tuple[str | None, str], int] = {}
        self._lines = context.source_text.splitlines()

    # -- scope helpers ---------------------------------------------------

    @property
    def function_name(self) -> str | None:
        return self.scope_stack[-1][0]

    @property
    def class_name(self) -> str | None:
        return self.scope_stack[-1][1]

    def _segment(self, node: ast.AST) -> str:
        try:
            return ast.get_source_segment(self.context.source_text, node) or ""
        except Exception:  # noqa: BLE001
            return ""

    # -- constant / expression resolution --------------------------------

    def resolve_parts(self, node: ast.AST | None) -> list[UrlPart]:
        if node is None:
            return []
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            return [literal(node.value)]
        if isinstance(node, ast.Name):
            return [variable(node.id)]
        if isinstance(node, ast.JoinedStr):
            parts: list[UrlPart] = []
            for value in node.values:
                if isinstance(value, ast.Constant) and isinstance(value.value, str):
                    parts.append(literal(value.value))
                elif isinstance(value, ast.FormattedValue):
                    parts.extend(self.resolve_parts(value.value))
                else:
                    parts.extend(self.resolve_parts(value))
            return parts
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            return self.resolve_parts(node.left) + self.resolve_parts(node.right)
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Mod):
            parts = self.resolve_parts(node.left)
            right = node.right
            values = right.elts if isinstance(right, ast.Tuple) else [right]
            for val in values:
                parts.extend(self.resolve_parts(val))
            return parts
        if isinstance(node, ast.Attribute):
            dotted = _dotted(node)
            return [variable(dotted or node.attr)]
        if isinstance(node, ast.Subscript):
            dotted = _dotted(node.value)
            key = _const_str(node.slice)
            if key and ("environ" in dotted or dotted == "environ"):
                return [env_reference(key)]
            # Known dict/list literals: config["weather"], ENDPOINTS[0]
            tail = dotted.rsplit(".", 1)[-1] if dotted else ""
            for table, table_key in (
                (self.dict_constants.get(dotted), key),
                (self.dict_constants.get(tail), key),
            ):
                if table is not None and key is not None and key in table:
                    return [literal(table[key])]
            idx = node.slice.value if isinstance(node.slice, ast.Constant) else None
            if isinstance(idx, int) and not isinstance(idx, bool):
                for lst in (self.list_constants.get(dotted), self.list_constants.get(tail)):
                    if lst is not None and -len(lst) <= idx < len(lst) and lst[idx]:
                        return [literal(lst[idx])]
            return [expression(self._segment(node))]
        if isinstance(node, ast.Call):
            dotted = _dotted(node.func)
            # os.getenv("X") / os.environ.get("X") / getenv("X")
            if "getenv" in dotted or dotted.endswith("environ.get"):
                key = _const_str(node.args[0]) if node.args else None
                if key:
                    return [env_reference(key)]
            # "<template>".format(x, ...)
            if isinstance(node.func, ast.Attribute) and node.func.attr == "format":
                parts = self.resolve_parts(node.func.value)
                extra: list[UrlPart] = []
                for arg in node.args:
                    extra.extend(self.resolve_parts(arg))
                # Substitute {} placeholders in order with the extra parts.
                joined: list[UrlPart] = []
                idx = 0
                for part in parts:
                    if part.kind == "literal" and "{}" in part.value:
                        chunks = part.value.split("{}")
                        for ci, chunk in enumerate(chunks):
                            if chunk:
                                joined.append(literal(chunk))
                            if ci < len(chunks) - 1 and idx < len(extra):
                                joined.append(extra[idx])
                                idx += 1
                    else:
                        joined.append(part)
                return joined
            # str(x) transparent
            if dotted == "str" and node.args:
                return self.resolve_parts(node.args[0])
            # URL joining helpers: urljoin(base, path)
            if (
                node.func
                and _dotted(node.func).endswith("urljoin")
                and len(node.args) >= 2
            ):
                return self.resolve_parts(node.args[0]) + self.resolve_parts(
                    node.args[1]
                )
            return [expression(self._segment(node) or dotted)]
        # f-string braces etc.
        return [expression(self._segment(node))]

    def resolve_url(self, node: ast.AST | None) -> Any:
        parts = self.resolve_parts(node)
        for part in parts:
            if part.kind == "variable":
                self.used_constants.add(part.value)
                self.used_constants.add(part.value.rsplit(".", 1)[-1])
        resolver = UrlResolver(self.constants)
        return resolver.resolve(
            parts, original_expression=self._segment(node) if node else None
        )

    def _track_constant(self, name: str, value_node: ast.AST, lineno: int) -> None:
        # Only simple string-valued expressions become known constants.
        parts = self.resolve_parts(value_node)
        if parts and all(p.kind == "literal" for p in parts):
            text = "".join(p.value for p in parts)
            self.constants[name] = text
            self.result.constants[name] = text
            tail = name.rsplit(".", 1)[-1]
            self.constants.setdefault(tail, text)
            if text.startswith(("http://", "https://", "ws://", "wss://")):
                self.url_constant_lines[name] = (lineno, text)
        elif parts and all(p.kind in {"literal", "variable"} for p in parts):
            # e.g. FULL = BASE + "/users" where BASE known.
            resolved = UrlResolver(self.constants).resolve(parts)
            if resolved.url:
                self.constants[name] = resolved.url
                self.result.constants[name] = resolved.url
                tail = name.rsplit(".", 1)[-1]
                self.constants.setdefault(tail, resolved.url)
        elif (
            parts
            and all(p.kind in {"literal", "variable", "env"} for p in parts)
            and any(p.kind == "env" for p in parts)
        ):
            # Env-derived base URL (os.getenv/os.environ): keep the
            # ${VAR} provenance template; the value is never read.
            resolved = UrlResolver(self.constants).resolve(parts)
            template = resolved.url or resolved.url_template
            if template:
                self.constants[name] = template
                self.result.constants[name] = template
                tail = name.rsplit(".", 1)[-1]
                self.constants.setdefault(tail, template)

    def _track_collections(self, name: str, value_node: ast.AST) -> None:
        """Remember literal string entries of dict/list assignments so
        ``config["weather"]`` / ``ENDPOINTS[0]`` lookups resolve."""

        def literal_text(node: ast.AST) -> str | None:
            parts = self.resolve_parts(node)
            if parts and all(p.kind == "literal" for p in parts):
                return "".join(p.value for p in parts)
            resolved = UrlResolver(self.constants).resolve(parts)
            return resolved.url or resolved.url_template

        if isinstance(value_node, ast.Dict):
            table: dict[str, str] = {}
            for key_node, val_node in zip(value_node.keys, value_node.values):
                key = _const_str(key_node) if key_node is not None else None
                if key is None:
                    continue
                text = literal_text(val_node)
                if text:
                    table[key] = text
            if table:
                self.dict_constants[name] = table
        elif isinstance(value_node, (ast.List, ast.Tuple)):
            items: list[str | None] = []
            for elt in value_node.elts:
                items.append(literal_text(elt))
            if any(items):
                self.list_constants[name] = items

    # -- imports -----------------------------------------------------------

    def visit_Import(self, node: ast.Import) -> None:
        for alias in node.names:
            local = alias.asname or alias.name.split(".")[0]
            real = alias.name
            self.result.imports.append(real)
            self.result.module_imports[local] = {
                "module": real,
                "name": "*",
            }
            if real.split(".")[0] in KNOWN_MODULES or real in KNOWN_MODULES:
                self.module_aliases[local] = real
                self.module_aliases[alias.name] = real
            provider = provider_for_sdk_package_name(
                real.split(".")[0]
            ) or provider_for_sdk_package_name(real)
            if provider is not None:
                self.sdk_modules[local] = (provider, real)
                self._emit_sdk_import(provider, real, node.lineno)
        self.generic_visit(node)

    def visit_ImportFrom(self, node: ast.ImportFrom) -> None:
        module = node.module or ""
        self.result.imports.append(module)
        root = module.split(".")[0]
        for alias in node.names:
            local = alias.asname or alias.name
            self.result.module_imports[local] = {
                "module": "." * node.level + module,
                "name": alias.name,
            }
            full = f"{module}.{alias.name}" if module else alias.name
            self.result.imports.append(full)
            if root in KNOWN_MODULES:
                self.func_aliases[local] = (root, alias.name)
                if alias.name in {"Client", "AsyncClient", "Session", "ClientSession"}:
                    self.class_aliases[local] = (root, alias.name)
            provider = provider_for_sdk_package_name(
                root
            ) or provider_for_sdk_package_name(module)
            if provider is not None:
                self.sdk_modules[local] = (provider, module)
                self.class_aliases.setdefault(local, (module, alias.name))
                self._emit_sdk_import(provider, module, node.lineno)
        self.generic_visit(node)

    def _emit_sdk_import(self, provider: Any, package: str, lineno: int) -> None:
        line_text = self._lines[lineno - 1] if 0 < lineno <= len(self._lines) else ""
        self.result.findings.append(
            self._adapter.sdk_finding(
                self.context,
                provider,
                line_number=lineno,
                sdk_package=package,
                confidence=0.6,
                evidence={
                    "pattern": line_text.strip(),
                    "sdk_usage_level": "imported",
                },
            )
        )

    # -- scopes -------------------------------------------------------------

    def visit_ClassDef(self, node: ast.ClassDef) -> None:
        # Track class-level base-url style assignments via generic visit.
        self.scope_stack.append((self.function_name, node.name))
        node_name = node.name
        _ = node_name
        for stmt in node.body:
            self.visit(stmt)
        self.scope_stack.pop()

    def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
        self.scope_stack.append((node.name, self.class_name))
        self.function_lines[(self.class_name, node.name)] = node.lineno
        arguments = (
            list(node.args.posonlyargs)
            + list(node.args.args)
            + list(node.args.kwonlyargs)
        )
        self.function_parameters[(self.class_name, node.name)] = [
            argument.arg for argument in arguments
        ]
        # Parameter defaults are lexical constants inside the body:
        # ``def fetch(url="https://…"): requests.get(url)`` resolves.
        saved: dict[str, str | None] = {}
        positional = list(node.args.posonlyargs) + list(node.args.args)
        defaults = [None] * (len(positional) - len(node.args.defaults)) + list(
            node.args.defaults
        )
        for arg, default in zip(positional, defaults):
            if default is None:
                continue
            parts = self.resolve_parts(default)
            if parts and all(p.kind == "literal" for p in parts):
                saved[arg.arg] = self.constants.get(arg.arg)
                text = "".join(p.value for p in parts)
                self.constants[arg.arg] = text
        for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults):
            if default is None:
                continue
            parts = self.resolve_parts(default)
            if parts and all(p.kind == "literal" for p in parts):
                saved[arg.arg] = self.constants.get(arg.arg)
                self.constants[arg.arg] = "".join(p.value for p in parts)
        for stmt in node.body:
            self.visit(stmt)
        for name, previous in saved.items():
            if previous is None:
                self.constants.pop(name, None)
            else:
                self.constants[name] = previous
        self.scope_stack.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    # -- assignments ---------------------------------------------------------

    def visit_Assign(self, node: ast.Assign) -> None:
        # Simple constant tracking.
        for target in node.targets:
            if isinstance(target, ast.Name):
                self._track_constant(target.id, node.value, node.lineno)
                self._track_collections(target.id, node.value)
                self._track_instance_assignment(target.id, node.value)
            elif isinstance(target, ast.Attribute):
                dotted = _dotted(target)
                if dotted:
                    self._track_constant(dotted, node.value, node.lineno)
                    # self.base_url = "..." style on an HTTP client instance
                    root = dotted.split(".")[0]
                    if root in self.instances and target.attr.lower() in {
                        "base_url",
                        "baseurl",
                    }:
                        self.instances[root]["base_parts"] = self.resolve_parts(
                            node.value
                        )
                    # self.client = httpx.Client(...) style: track by
                    # attribute tail so self.client.get(...) resolves.
                    self._track_instance_assignment(target.attr, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        if isinstance(node.target, ast.Name) and node.value is not None:
            self._track_constant(node.target.id, node.value, node.lineno)
            self._track_collections(node.target.id, node.value)
            self._track_instance_assignment(node.target.id, node.value)
        elif isinstance(node.target, ast.Attribute) and node.value is not None:
            self._track_instance_assignment(node.target.attr, node.value)
        self.generic_visit(node)

    def _track_instance_assignment(self, name: str, value: ast.AST) -> None:
        if not isinstance(value, ast.Call):
            # client = some_sdk_client (aliasing) - keep existing mapping.
            return
        func = value.func
        # httpx.Client(...) / requests.Session() / aiohttp.ClientSession(...)
        library = None
        base_kw = None
        for kw in value.keywords:
            if kw.arg and kw.arg.lower() in {"base_url", "baseurl"}:
                base_kw = kw.value
        dotted = _dotted(func)
        segments = dotted.split(".") if dotted else []
        if isinstance(func, ast.Attribute):
            module_local = segments[0] if segments else ""
            module = self.module_aliases.get(module_local, module_local)
            key = (module.split(".")[0], func.attr)
            if key in CLIENT_CLASSES:
                library = CLIENT_CLASSES[key]
        elif isinstance(func, ast.Name):
            if func.id in self.class_aliases:
                key = self.class_aliases[func.id]
                library = CLIENT_CLASSES.get(key)
                if library is None:
                    # SDK class imported via `from sdk import ClientClass`.
                    provider = provider_for_sdk_package_name(
                        key[0].split(".")[0]
                    ) or provider_for_sdk_package_name(key[0])
                    if provider is not None:
                        self.sdk_instances[name] = (provider, key[0])
                        line_text = (
                            self._lines[value.lineno - 1]
                            if value.lineno <= len(self._lines)
                            else ""
                        )
                        self.result.findings.append(
                            self._adapter.sdk_finding(
                                self.context,
                                provider,
                                line_number=value.lineno,
                                sdk_package=key[0],
                                confidence=0.8,
                                function_name=self.function_name,
                                class_name=self.class_name,
                                evidence={
                                    "pattern": self._segment(value),
                                    "sdk_usage_level": "instantiated",
                                    "code": line_text.strip(),
                                },
                            )
                        )
                        return
            else:
                provider_info = self.sdk_modules.get(func.id)
                if provider_info is not None:
                    provider, package = provider_info
                    self.sdk_instances[name] = (provider, package)
                    line_text = (
                        self._lines[value.lineno - 1]
                        if value.lineno <= len(self._lines)
                        else ""
                    )
                    self.result.findings.append(
                        self._adapter.sdk_finding(
                            self.context,
                            provider,
                            line_number=value.lineno,
                            sdk_package=package,
                            confidence=0.8,
                            function_name=self.function_name,
                            class_name=self.class_name,
                            evidence={
                                "pattern": self._segment(value),
                                "sdk_usage_level": "instantiated",
                                "code": line_text.strip(),
                            },
                        )
                    )
                    return
                # Name matches a known SDK client class imported via `from x import Y`
                # handled above through class_aliases; also bare OpenAI()/Stripe().
                provider = provider_for_sdk_package_name(func.id.lower())
                if provider is not None:
                    self.sdk_instances[name] = (provider, func.id.lower())
                    return
        if library is not None:
            inst: dict[str, Any] = {
                "library": library,
                "base_parts": None,
                "line_number": getattr(value, "lineno", None),
            }
            if base_kw is not None:
                inst["base_parts"] = self.resolve_parts(base_kw)
                inst["base_node"] = base_kw
            self.instances[name] = inst
            if base_kw is not None:
                resolved = UrlResolver(self.constants).resolve(
                    inst["base_parts"], original_expression=self._segment(value)
                )
                self.result.findings.append(
                    self._adapter.make_finding(
                        self.context,
                        integration_type=IntegrationType.CONFIGURATION,
                        line_number=value.lineno,
                        detection_method=DetectionMethod.PYTHON_AST,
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
                            "pattern": self._segment(value),
                            "client_initialization": True,
                            "resolution_reason": resolved.reason,
                        },
                    )
                )

    # -- calls ---------------------------------------------------------------

    def _instance_key(self, dotted: str) -> str | None:
        """First dotted segment naming a tracked HTTP client instance."""
        for segment in dotted.split("."):
            if segment in self.instances:
                return segment
        return None

    def _sdk_instance_parts(self, parts: list[str]) -> tuple[int, Any, Any] | None:
        """Locate an SDK instance segment (``client`` or ``self.client``)."""
        for idx, segment in enumerate(parts[:-1]):
            if segment in self.sdk_instances:
                provider, package = self.sdk_instances[segment]
                return idx, provider, package
        return None

    def _instance_library_and_base(
        self, root: str
    ) -> tuple[str | None, list[UrlPart] | None]:
        inst = self.instances.get(root)
        if inst is None:
            return None, None
        return inst.get("library"), inst.get("base_parts")

    def _emit_http_call(
        self,
        node: ast.Call,
        *,
        library: str,
        method: str | None,
        url_node: ast.AST | None,
        base_parts: list[UrlPart] | None = None,
        pattern: str,
    ) -> None:
        if url_node is None:
            return
        parts = self.resolve_parts(url_node)
        for part in parts:
            if part.kind == "variable":
                self.used_constants.add(part.value)
                self.used_constants.add(part.value.rsplit(".", 1)[-1])
        resolved = UrlResolver(self.constants).resolve(
            parts,
            original_expression=self._segment(url_node) or self._segment(node),
            base_parts=base_parts,
        )
        self.result.findings.append(
            self._adapter.finding_from_resolved(
                self.context,
                resolved,
                line_number=node.lineno,
                end_line_number=getattr(node, "end_lineno", None),
                http_method=method,
                http_client_library=library,
                function_name=self.function_name,
                class_name=self.class_name,
                evidence={
                    "pattern": pattern,
                    "code": self._segment(node),
                },
                detection_method=DetectionMethod.PYTHON_AST,
            )
        )

    def _url_argument(self, node: ast.Call) -> ast.AST | None:
        if node.args:
            return node.args[0]
        for kw in node.keywords:
            if kw.arg in {"url", "uri", "endpoint"}:
                return kw.value
        return None

    def _method_argument(self, node: ast.Call) -> str | None:
        if node.args:
            val = _const_str(node.args[0])
            if val:
                return val.upper()
        for kw in node.keywords:
            if kw.arg == "method":
                val = _const_str(kw.value)
                if val:
                    return val.upper()
        return None

    def visit_Call(self, node: ast.Call) -> None:
        func = node.func
        segment = self._segment(node)

        # SDK operation: root is an SDK instance or SDK module,
        # e.g. client.chat.completions.create(...) / stripe.Charge.create(...)
        dotted = _dotted(func)
        if dotted:
            parts = dotted.split(".")
            root = parts[0]
            sdk_match = self._sdk_instance_parts(parts)
            if sdk_match is not None:
                sdk_idx, provider, package = sdk_match
                operation = ".".join(parts[sdk_idx + 1 :])
                # Instantiation itself (OpenAI(...)) is not an operation.
                if operation:
                    self.result.findings.append(
                        self._adapter.sdk_finding(
                            self.context,
                            provider,
                            line_number=node.lineno,
                            sdk_package=package if isinstance(package, str) else None,
                            operation=operation,
                            confidence=0.85,
                            function_name=self.function_name,
                            class_name=self.class_name,
                            evidence={
                                "pattern": segment,
                                "sdk_usage_level": "operation",
                            },
                        )
                    )
                    self.generic_visit(node)
                    return
            if root in self.sdk_modules and len(parts) >= 2:
                provider, package = self.sdk_modules[root]
                operation = ".".join(parts[1:])
                self.result.findings.append(
                    self._adapter.sdk_finding(
                        self.context,
                        provider,
                        line_number=node.lineno,
                        sdk_package=package,
                        operation=operation,
                        confidence=0.8,
                        function_name=self.function_name,
                        class_name=self.class_name,
                        evidence={"pattern": segment, "sdk_usage_level": "operation"},
                    )
                )
                self.generic_visit(node)
                return

        if isinstance(func, ast.Attribute):
            attr = func.attr
            # urllib.request.urlopen(url) / Request(url, method=...)
            owner_dotted = _dotted(func.value)
            if attr in {"urlopen", "Request"} and "urllib" in owner_dotted:
                method = None
                if attr == "Request":
                    for kw in node.keywords:
                        if kw.arg == "method":
                            kw_val = _const_str(kw.value)
                            method = kw_val.upper() if kw_val else None
                    if method is None:
                        has_data = (
                            any(kw.arg == "data" for kw in node.keywords)
                            or len(node.args) >= 2
                        )
                        method = "POST" if has_data else "GET"
                else:
                    method = "GET"
                self._emit_http_call(
                    node,
                    library="urllib",
                    method=method,
                    url_node=self._url_argument(node),
                    pattern=f"urllib.request.{attr}",
                )
                self.generic_visit(node)
                return
            # module verb calls: requests.get / httpx.post / req.post (alias)
            owner_root = owner_dotted.split(".")[0] if owner_dotted else ""
            module = self.module_aliases.get(owner_root)
            if module is not None:
                lib = module.split(".")[0]
                if attr.upper() in HTTP_METHODS:
                    self._emit_http_call(
                        node,
                        library=lib,
                        method=attr.upper(),
                        url_node=self._url_argument(node),
                        pattern=f"{lib}.{attr.lower()}",
                    )
                elif attr.lower() in {"request", "stream"}:
                    method = self._method_argument(node)
                    if attr.lower() == "request":
                        url_node = (
                            node.args[1]
                            if len(node.args) >= 2
                            else self._url_argument(node)
                        )
                        self._emit_http_call(
                            node,
                            library=lib,
                            method=method,
                            url_node=url_node,
                            pattern=f"{lib}.request",
                        )
                    else:
                        self._emit_http_call(
                            node,
                            library=lib,
                            method=method or "GET",
                            url_node=self._url_argument(node),
                            pattern=f"{lib}.stream",
                        )
                elif attr.lower() in {
                    "client",
                    "asyncclient",
                    "session",
                    "clientsession",
                }:
                    # Constructor handled in assignment tracking; inline
                    # chained use e.g. httpx.Client().get(url) handled below
                    # via value-call logic, so just visit children.
                    pass
                self.generic_visit(node)
                return
            # Instance verb calls: client.get(...) / session.post(...) /
            # self.client.get(...)
            inst_key = self._instance_key(owner_dotted)
            if inst_key is not None and attr.upper() in HTTP_METHODS:
                library, base_parts = self._instance_library_and_base(inst_key)
                self._emit_http_call(
                    node,
                    library=library or "http",
                    method=attr.upper(),
                    url_node=self._url_argument(node),
                    base_parts=base_parts,
                    pattern=f"{inst_key}.{attr.lower()}",
                )
                self.generic_visit(node)
                return
            if inst_key is not None and attr.lower() == "request":
                library, base_parts = self._instance_library_and_base(inst_key)
                method = self._method_argument(node)
                url_node = (
                    node.args[1] if len(node.args) >= 2 else self._url_argument(node)
                )
                self._emit_http_call(
                    node,
                    library=library or "http",
                    method=method,
                    url_node=url_node,
                    base_parts=base_parts,
                    pattern=f"{inst_key}.request",
                )
                self.generic_visit(node)
                return
            # Inline client construction: httpx.Client(base_url=...).get(...)
            if isinstance(func.value, ast.Call):
                inner = func.value
                inner_dotted = _dotted(inner.func)
                inner_parts = inner_dotted.split(".") if inner_dotted else []
                if inner_parts:
                    mod = self.module_aliases.get(inner_parts[0], inner_parts[0])
                    libroot = mod.split(".")[0]
                    if libroot in KNOWN_MODULES and attr.upper() in HTTP_METHODS:
                        base_parts = None
                        for kw in inner.keywords:
                            if kw.arg and kw.arg.lower() in {"base_url", "baseurl"}:
                                base_parts = self.resolve_parts(kw.value)
                        self._emit_http_call(
                            node,
                            library=libroot,
                            method=attr.upper(),
                            url_node=self._url_argument(node),
                            base_parts=base_parts,
                            pattern=f"{libroot}.Client().{attr.lower()}",
                        )
                        self.generic_visit(node)
                        return
            # aiohttp: session.get(...) where session from
            # `async with aiohttp.ClientSession() as session:` handled via
            # instance tracking in visit of AsyncWith below; also
            # `await session.get(url)` covered by instance map.
        elif isinstance(func, ast.Name):
            # from requests import get as fetch_users -> fetch_users(url)
            if func.id in self.func_aliases:
                module, attr = self.func_aliases[func.id]
                if attr.upper() in HTTP_METHODS:
                    self._emit_http_call(
                        node,
                        library=module,
                        method=attr.upper(),
                        url_node=self._url_argument(node),
                        pattern=f"{module}.{attr.lower()}",
                    )
                elif attr.lower() in {"request", "urlopen"}:
                    method = self._method_argument(node) or "GET"
                    url_node = (
                        node.args[1]
                        if len(node.args) >= 2 and attr.lower() == "request"
                        else self._url_argument(node)
                    )
                    self._emit_http_call(
                        node,
                        library=module,
                        method=method,
                        url_node=url_node,
                        pattern=f"{module}.{attr.lower()}",
                    )
                self.generic_visit(node)
                return
            # Bare SDK class instantiation not assigned:
            # OpenAI() / Stripe() as a statement or nested expression.
            if func.id in self.class_aliases:
                module, _attr = self.class_aliases[func.id]
                provider = provider_for_sdk_package_name(
                    module.split(".")[0]
                ) or provider_for_sdk_package_name(module)
                if provider is not None and func.id not in self.sdk_instances.values():
                    self.result.findings.append(
                        self._adapter.sdk_finding(
                            self.context,
                            provider,
                            line_number=node.lineno,
                            sdk_package=module,
                            confidence=0.75,
                            function_name=self.function_name,
                            class_name=self.class_name,
                            evidence={
                                "pattern": segment,
                                "sdk_usage_level": "instantiated",
                            },
                        )
                    )

        self.generic_visit(node)

    def visit_AsyncWith(self, node: ast.AsyncWith) -> None:
        for item in node.items:
            if isinstance(item.context_expr, ast.Call) and isinstance(
                item.optional_vars, ast.Name
            ):
                # Reuse assignment tracking for ClientSession() etc.
                self._track_instance_assignment(
                    item.optional_vars.id, item.context_expr
                )
        self.generic_visit(node)

    visit_With = visit_AsyncWith

    def _emit_literal_url_configs(self, tree: ast.AST) -> None:
        """Emit configuration findings for absolute URL literals inside
        dict/list/tuple/set literals, function defaults, and call
        keyword arguments — contexts the call-site analysis does not
        otherwise attribute (e.g. ``{"stripe": "https://api.stripe.com"}``).
        Findings already covering the same (line, url) win.
        """
        import re as _re

        covered = {
            (f.line_number, f.url or f.url_template)
            for f in self.result.findings
            if f.url or f.url_template
        }
        url_re = _re.compile(r"^(?:https?|wss?)://[^\s\"']+$")

        def emit(node: ast.AST) -> None:
            for child in ast.walk(node):
                if not (
                    isinstance(child, ast.Constant)
                    and isinstance(child.value, str)
                    and url_re.match(child.value.strip())
                ):
                    continue
                text = child.value.strip()
                key = (child.lineno, text)
                if key in covered:
                    continue
                covered.add(key)
                line_text = (
                    self._lines[child.lineno - 1]
                    if child.lineno <= len(self._lines)
                    else ""
                )
                self.result.findings.append(
                    self._adapter.make_finding(
                        self.context,
                        integration_type=IntegrationType.CONFIGURATION,
                        line_number=child.lineno,
                        detection_method=DetectionMethod.PYTHON_AST,
                        resolution_status=ResolutionStatus.INFERRED,
                        confidence=0.55,
                        url=text,
                        url_template=text,
                        original_expression=line_text.strip(),
                        evidence={
                            "pattern": line_text.strip()[:300],
                            "context": "literal_collection_or_default",
                            "resolution_reason": "Absolute URL literal in a collection/default/keyword context; not attributed to a detected HTTP call in this file",
                        },
                    )
                )

        for node in ast.walk(tree):
            if isinstance(node, (ast.Dict, ast.List, ast.Tuple, ast.Set)):
                emit(node)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                for default in list(node.args.defaults) + [
                    d for d in node.args.kw_defaults if d is not None
                ]:
                    emit(default)
            elif isinstance(node, ast.Call):
                for kw in node.keywords:
                    if kw.value is not None:
                        emit(kw.value)

    def finish(self, tree: ast.AST | None = None) -> None:
        """Emit configuration findings for unused URL constants."""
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
                "exported": not name.startswith("_"),
            }
        for finding in self.result.findings:
            if (
                finding.integration_type != IntegrationType.DIRECT_HTTP
                or not finding.function_name
                or finding.class_name
            ):
                continue
            parameters = self.function_parameters.get((None, finding.function_name), [])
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
                "exported": not finding.function_name.startswith("_"),
            }
        if tree is not None:
            self._emit_literal_url_configs(tree)
        for name, (lineno, text) in self.url_constant_lines.items():
            tail = name.rsplit(".", 1)[-1]
            if tail in self.used_constants or name in self.used_constants:
                continue
            line_text = (
                self._lines[lineno - 1] if 0 < lineno <= len(self._lines) else ""
            )
            from app.scanner.url_resolution import UrlResolver as _R

            resolved = _R(self.constants).resolve_text(
                text, original_expression=line_text.strip()
            )
            self.result.findings.append(
                self._adapter.make_finding(
                    self.context,
                    integration_type=IntegrationType.CONFIGURATION,
                    line_number=lineno,
                    detection_method=DetectionMethod.PYTHON_AST,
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


class PythonAdapter(LanguageAdapter):
    """Python adapter using the stdlib AST parser."""

    language = "python"
    detection_method = DetectionMethod.PYTHON_AST

    def supports(self, language: str) -> bool:
        return language == "python"

    def scan(self, context: AdapterContext) -> AdapterResult:
        result = AdapterResult()
        try:
            tree = ast.parse(context.source_text, filename=context.relative_path)
        except SyntaxError as exc:
            result.parse_error = f"SyntaxError at line {exc.lineno or 1}"
            return result
        visitor = _PythonVisitor(context)
        visitor._adapter = self  # type: ignore[attr-defined]
        visitor.visit(tree)
        visitor.finish(tree)
        return visitor.result
