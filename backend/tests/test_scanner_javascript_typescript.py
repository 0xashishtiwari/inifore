"""JavaScript/TypeScript Tree-sitter adapter tests."""

from pathlib import Path

from app.scanner import RepositoryScanner
from app.scanner.models import IntegrationType, ResolutionStatus
from tests.scanner_helpers import copy_fixture, line_of, scan_text


def _direct(report, url):
    return [
        f
        for f in report.findings
        if f.integration_type == IntegrationType.DIRECT_HTTP and f.url == url
    ]


def test_javascript_fixture(tmp_path: Path) -> None:
    workspace = copy_fixture(tmp_path, "javascript")
    report = RepositoryScanner().scan(workspace)
    content = (workspace / "app.js").read_text(encoding="utf-8")

    users = _direct(report, "https://api.example.com/users")
    assert len(users) == 1
    assert users[0].http_client_library == "axios"
    assert users[0].function_name == "loadUsers"
    assert users[0].line_number == line_of(content, "apiClient.get")

    created = _direct(report, "https://direct.example.com/things")
    assert len(created) == 1
    assert created[0].http_method == "POST"
    assert created[0].http_client_library == "fetch"

    scoped = _direct(report, "https://api.example.com/scoped")
    assert len(scoped) == 1 and scoped[0].line_number == line_of(
        content, "fetch(`${BASE_URL}/scoped`)"
    )

    unresolved = [
        f for f in report.findings if f.resolution_status == ResolutionStatus.UNRESOLVED
    ]
    assert len(unresolved) == 1
    assert unresolved[0].url is None
    assert "computeUrl" in (unresolved[0].url_template or "")

    sdk = [f for f in report.findings if f.integration_type == IntegrationType.SDK]
    assert {f.sdk_name for f in sdk} == {"OpenAI"}
    assert any(f.evidence.get("operation") == "chat.completions.create" for f in sdk)
    assert all(f.url is None for f in sdk)

    config = [
        f
        for f in report.findings
        if f.integration_type == IntegrationType.CONFIGURATION
    ]
    assert any(f.url == "https://api.example.com" for f in config)


def test_typescript_fixture(tmp_path: Path) -> None:
    workspace = copy_fixture(tmp_path, "typescript")
    report = RepositoryScanner().scan(workspace)
    content = (workspace / "app.ts").read_text(encoding="utf-8")

    put = _direct(report, "https://api.example.com/v1/users/1")
    assert len(put) == 1
    assert put[0].http_method == "PUT"
    assert put[0].line_number == line_of(content, "client.put")

    env_call = [
        f for f in report.findings if f.resolution_status == ResolutionStatus.UNRESOLVED
    ]
    assert len(env_call) == 1
    assert "${API_BASE_URL}" in (env_call[0].url_template or "")


def test_method_names_alone_do_not_establish_http_usage(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "a.ts",
        "const apiClient = new ApiClient();\n"
        'apiClient.get("/users");\n'
        'requestService.send("/payments");\n'
        'queue.post("/messages");\n',
    )
    assert not [
        finding
        for finding in report.findings
        if finding.integration_type == IntegrationType.DIRECT_HTTP
    ]


def test_axios_request_config_and_alias(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "a.js",
        "import http from 'axios';\n"
        "http.request({ method: 'DELETE', url: 'https://api.example.com/x/1' });\n"
        "http({ method: 'PATCH', url: 'https://api.example.com/y' });\n",
    )
    by_url = {f.url: f.http_method for f in report.findings if f.url}
    assert by_url["https://api.example.com/x/1"] == "DELETE"
    assert by_url["https://api.example.com/y"] == "PATCH"


def test_fetch_options_method_and_concat(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "a.ts",
        'const HOST = "https://api.example.com";\n'
        'fetch(HOST + "/concat", { method: "PUT" });\n'
        "const url = `${HOST}/assigned`;\n"
        "fetch(url);\n",
    )
    by_url = {f.url: f for f in report.findings if f.url}
    assert by_url["https://api.example.com/concat"].http_method == "PUT"
    assert by_url["https://api.example.com/assigned"].http_method == "GET"


def test_fetch_ternary_method_is_unknown(tmp_path: Path) -> None:
    # A ternary method expression must not be recorded as the raw
    # expression text (it overflowed the http_method column on
    # Postgres and wedged a real scan in PROCESSING).
    report = scan_text(
        tmp_path,
        "form.ts",
        "const isEdit = true;\n"
        'fetch("https://api.example.com/items", { method: isEdit ? "PATCH" : "POST" });\n'
        'fetch("https://api.example.com/other", { method: "PUT" });\n',
    )
    by_url = {
        f.url or f.url_template: f for f in report.findings if f.url or f.url_template
    }
    assert by_url["https://api.example.com/items"].http_method is None
    assert by_url["https://api.example.com/other"].http_method == "PUT"


def test_imported_axios_client_resolves_base_url_across_files(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "config.ts").write_text(
        'export const API_BASE_URL = "https://payments.example.net";\n',
        encoding="utf-8",
    )
    (workspace / "other-config.ts").write_text(
        'export const API_BASE_URL = "https://unrelated.example.org";\n',
        encoding="utf-8",
    )
    (workspace / "client.ts").write_text(
        'import axios from "axios";\n'
        'import { API_BASE_URL } from "./config";\n'
        "export const client = axios.create({ baseURL: API_BASE_URL });\n",
        encoding="utf-8",
    )
    (workspace / "payments.ts").write_text(
        'import { client } from "./client";\n'
        'client.get("/v1/payments");\n',
        encoding="utf-8",
    )
    report = RepositoryScanner().scan(workspace)
    findings = [
        finding
        for finding in report.findings
        if finding.source_file == "payments.ts"
        and finding.integration_type == IntegrationType.DIRECT_HTTP
    ]
    assert len(findings) == 1
    finding = findings[0]
    assert finding.url == "https://payments.example.net/v1/payments"
    assert finding.http_method == "GET"
    assert finding.http_client_library == "axios"
    assert finding.line_number == 2
    assert finding.evidence["cross_file_http_client"] == {
        "definition_file": "client.ts",
        "definition_symbol": "client",
        "definition_line": 3,
        "http_client_library": "axios",
        "base_url": "https://payments.example.net",
    }


def test_imported_custom_wrapper_links_call_to_underlying_client(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "client.ts").write_text(
        'import axios from "axios";\n'
        'const client = axios.create({ baseURL: "https://payments.example.net" });\n'
        "export function send(path: string) {\n"
        "  return client.post(path);\n"
        "}\n",
        encoding="utf-8",
    )
    (workspace / "payments.ts").write_text(
        'import * as requestService from "./client";\n'
        'requestService.send("/v1/payments");\n',
        encoding="utf-8",
    )
    report = RepositoryScanner().scan(workspace)
    findings = [
        finding
        for finding in report.findings
        if finding.source_file == "payments.ts"
        and finding.integration_type == IntegrationType.DIRECT_HTTP
    ]
    assert len(findings) == 1
    finding = findings[0]
    assert finding.url == "https://payments.example.net/v1/payments"
    assert finding.http_method == "POST"
    assert finding.http_client_library == "axios"
    assert finding.detection_method.value == "data_flow"
    assert finding.line_number == 2
    assert finding.evidence["wrapper_definition"] == {
        "source_file": "client.ts",
        "symbol": "send",
        "line_number": 3,
    }
    assert finding.evidence["underlying_request"]["line_number"] == 4


def test_got_and_ky(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "a.js",
        "import got from 'got';\n"
        "import ky from 'ky';\n"
        "got.post('https://api.example.com/got', { json: {} });\n"
        "ky.get('https://api.example.com/ky');\n",
    )
    by_url = {f.url: f for f in report.findings if f.url}
    assert by_url["https://api.example.com/got"].http_method == "POST"
    assert by_url["https://api.example.com/got"].http_client_library == "got"
    assert by_url["https://api.example.com/ky"].http_client_library == "ky"


def test_stripe_sdk_js(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "pay.js",
        "import Stripe from 'stripe';\n"
        "const stripe = new Stripe('sk_test_redacted_placeholder');\n"
        "stripe.charges.create({ amount: 100 });\n",
    )
    sdk = [f for f in report.findings if f.integration_type == IntegrationType.SDK]
    assert sdk
    assert {f.provider_name for f in sdk} == {"Stripe"}
    assert any("charges" in (f.evidence.get("operation") or "") for f in sdk)
    blob = repr([f.model_dump(mode="json") for f in report.findings])
    assert "sk_test_redacted_placeholder" not in blob
    assert "[REDACTED]" in blob


def test_unknown_sdk_requires_client_initialization_and_tracks_operation(
    tmp_path: Path,
) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "payments.js").write_text(
        'import AcmePay from "acme-pay-sdk";\n'
        "const client = new AcmePay({ token: process.env.ACME_KEY });\n"
        "client.payments.create({ amount: 10 });\n",
        encoding="utf-8",
    )
    (workspace / "package.json").write_text(
        '{"dependencies": {"acme-pay-sdk": "^1.2.3"}}\n',
        encoding="utf-8",
    )
    report = RepositoryScanner().scan(workspace)
    sdk = [
        finding
        for finding in report.findings
        if finding.integration_type == IntegrationType.SDK
        and finding.sdk_package == "acme-pay-sdk"
    ]
    assert {
        finding.evidence.get("sdk_usage_level") for finding in sdk
    } == {"imported", "instantiated", "operation"}
    operation = next(
        finding
        for finding in sdk
        if finding.evidence.get("sdk_usage_level") == "operation"
    )
    assert operation.evidence["operation"] == "payments.create"
    assert operation.url is None
    blob = repr([finding.model_dump(mode="json") for finding in sdk])
    assert "process.env.ACME_KEY" not in blob
    dependency = next(
        finding
        for finding in report.findings
        if finding.integration_type == IntegrationType.DEPENDENCY
        and finding.sdk_package == "acme-pay-sdk"
    )
    assert dependency.dependency_version == "1.2.3"
    assert dependency.evidence["sdk_usage_level"] == "dependency_only"
    assert all(finding.dependency_version == "1.2.3" for finding in sdk)
