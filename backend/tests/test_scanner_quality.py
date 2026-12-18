"""Labelled-fixture quality measurement (precision/recall per language)."""

import shutil
from pathlib import Path

from app.scanner import RepositoryScanner
from app.scanner.metrics import ExpectedFinding, evaluate, evaluate_by_technique
from tests.scanner_helpers import copy_fixture, line_of

FIXTURE_LANGS = [
    "python",
    "javascript",
    "typescript",
    "java",
    "go",
    "php",
    "csharp",
    "ruby",
]


def _expectations(tmp_path: Path, language: str) -> tuple[Path, list[ExpectedFinding]]:
    workspace = copy_fixture(tmp_path, language)
    files = {
        "python": "app.py",
        "javascript": "app.js",
        "typescript": "app.ts",
        "java": "Main.java",
        "go": "main.go",
        "php": "index.php",
        "csharp": "Program.cs",
        "ruby": "app.rb",
    }
    name = files[language]
    content = (workspace / name).read_text(encoding="utf-8")

    def exp(needle: str, itype: str, **kw) -> ExpectedFinding:
        return ExpectedFinding(
            language=language,
            source_file=name,
            line_number=line_of(content, needle),
            integration_type=itype,
            detection_method=(
                "sdk_analysis"
                if itype == "sdk"
                else "python_ast"
                if language == "python"
                else "tree_sitter"
            ),
            **kw,
        )

    builders = {
        "python": lambda: [
            exp("from openai import", "sdk", sdk_name="OpenAI"),
            exp(
                "USERS_API_URL =",
                "configuration",
                url="https://api.example.com/v1/users",
            ),
            exp(
                "UNUSED_API_URL =",
                "configuration",
                url="https://unused.example.com/status",
            ),
            exp(
                "req.get(BASE_URL",
                "direct_http",
                url="https://api.example.com/users",
                http_method="GET",
            ),
            exp(
                "req.post(f",
                "direct_http",
                url="https://api.example.com/items",
                http_method="POST",
            ),
            exp(
                "httpx.get(",
                "direct_http",
                url="https://direct.example.com/things",
                http_method="GET",
            ),
            exp("httpx.Client(", "configuration", url="https://api.example.com"),
            exp(
                "client.delete(",
                "direct_http",
                url="https://api.example.com/v1/things/1",
                http_method="DELETE",
            ),
            exp(
                "os.getenv",
                "direct_http",
                url_template="${DYNAMIC_URL}",
                http_method="GET",
            ),
            exp("headers={", "direct_http", url_template="{url}", http_method="GET"),
            exp("client = OpenAI()", "sdk", sdk_name="OpenAI"),
            exp("chat.completions.create", "sdk", sdk_name="OpenAI"),
        ],
        "javascript": lambda: [
            exp('from "openai"', "sdk", sdk_name="OpenAI"),
            exp("axios.create", "configuration", url="https://api.example.com"),
            exp(
                "UNUSED_API_URL =",
                "configuration",
                url="https://unused.example.com/health",
            ),
            exp(
                "apiClient.get",
                "direct_http",
                url="https://api.example.com/users",
                http_method="GET",
            ),
            exp(
                'fetch("https://direct.example.com/things"',
                "direct_http",
                url="https://direct.example.com/things",
                http_method="POST",
            ),
            exp(
                "fetch(`${BASE_URL}/scoped`)",
                "direct_http",
                url="https://api.example.com/scoped",
                http_method="GET",
            ),
            exp("fetch(computeUrl())", "direct_http", http_method="GET"),
            exp("new OpenAI()", "sdk", sdk_name="OpenAI"),
            exp("openai.chat.completions.create", "sdk", sdk_name="OpenAI"),
        ],
        "typescript": lambda: [
            exp("axios.create", "configuration", url="https://api.example.com"),
            exp(
                "axios.get",
                "direct_http",
                url="https://api.example.com/users",
                http_method="GET",
            ),
            exp(
                "client.put",
                "direct_http",
                url="https://api.example.com/v1/users/1",
                http_method="PUT",
            ),
            exp(
                "process.env.API_BASE_URL",
                "direct_http",
                url_template="${API_BASE_URL}/items",
                http_method="GET",
            ),
        ],
        "java": lambda: [
            exp(
                "HttpRequest.newBuilder",
                "direct_http",
                url="https://api.example.com/users",
                http_method="GET",
            ),
            exp(
                "restTemplate.getForObject",
                "direct_http",
                url="https://api.example.com/items",
                http_method="GET",
            ),
            exp(
                "new Request.Builder()",
                "direct_http",
                url="https://okhttp.example.com/ping",
                http_method="GET",
            ),
            exp(
                "webClient.get()",
                "direct_http",
                url="https://webclient.example.com/things",
                http_method="GET",
            ),
            exp(
                "Object users()", "direct_http", url_template="users", http_method="GET"
            ),
        ],
        "go": lambda: [
            exp(
                "http.Get(",
                "direct_http",
                url="https://api.example.com/users",
                http_method="GET",
            ),
            exp(
                "http.NewRequest(",
                "direct_http",
                url="https://api.example.com/items",
                http_method="POST",
            ),
            exp("SetBaseURL(", "configuration", url="https://resty.example.com"),
            exp(
                ".R().Get(",
                "direct_http",
                url="https://resty.example.com/things",
                http_method="GET",
            ),
        ],
        "php": lambda: [
            exp(
                "$client->get(",
                "direct_http",
                url="https://api.example.com/users",
                http_method="GET",
            ),
            exp(
                "Http::post(",
                "direct_http",
                url="https://api.example.com/items",
                http_method="POST",
            ),
            exp(
                'curl_init("https://curl.example.com/things")',
                "direct_http",
                url="https://curl.example.com/things",
                http_method="GET",
            ),
            exp(
                "curl_setopt(",
                "direct_http",
                url="https://curl.example.com/options",
                http_method="GET",
            ),
        ],
        "csharp": lambda: [
            exp(
                "GetAsync(",
                "direct_http",
                url="https://api.example.com/users",
                http_method="GET",
            ),
            exp(
                "HttpRequestMessage(",
                "direct_http",
                url="https://api.example.com/items",
                http_method="POST",
            ),
            exp(
                "new RestClient(", "configuration", url="https://restsharp.example.com"
            ),
            exp(
                "new RestRequest(",
                "direct_http",
                url="https://restsharp.example.com/things",
                http_method="PUT",
            ),
        ],
        "ruby": lambda: [
            exp(
                "Net::HTTP.get(",
                "direct_http",
                url="https://api.example.com/users",
                http_method="GET",
            ),
            exp("Faraday.new(", "configuration", url="https://faraday.example.com"),
            exp(
                "conn.get(",
                "direct_http",
                url="https://faraday.example.com/things",
                http_method="GET",
            ),
            exp(
                "HTTParty.post(",
                "direct_http",
                url="https://httparty.example.com/items",
                http_method="POST",
            ),
        ],
    }
    return workspace, builders[language]()


def test_fixture_quality_per_language(tmp_path: Path) -> None:
    for language in FIXTURE_LANGS:
        workspace, expected = _expectations(tmp_path, language)
        report = RepositoryScanner().scan(workspace)
        metrics = evaluate(report.findings, expected)[language]
        summary = metrics.summary()
        assert metrics.false_negatives == 0, (language, summary)
        assert metrics.false_positives == 0, (language, summary)
        assert metrics.precision == 1.0, (language, summary)
        assert metrics.recall == 1.0, (language, summary)
        assert metrics.f1 == 1.0, (language, summary)
        assert summary["url_accuracy"] == 1.0, (language, summary)
        assert summary["method_accuracy"] == 1.0, (language, summary)
        assert summary["sdk_accuracy"] == 1.0, (language, summary)
        assert summary["location_accuracy"] == 1.0, (language, summary)
        technique_metrics = evaluate_by_technique(report.findings, expected)
        for (metric_language, technique), technique_score in technique_metrics.items():
            if metric_language != language:
                continue
            assert technique_score.false_negatives == 0, (
                language,
                technique,
                technique_score.summary(),
            )
            assert technique_score.false_positives == 0, (
                language,
                technique,
                technique_score.summary(),
            )
            assert technique_score.f1 == 1.0, (
                language,
                technique,
                technique_score.summary(),
            )


def test_discovery_benchmark_by_language_and_technique(tmp_path: Path) -> None:
    fixture = Path(__file__).parent / "fixtures" / "benchmark" / "javascript"
    workspace = tmp_path / "discovery-javascript"
    shutil.copytree(fixture, workspace)
    report = RepositoryScanner().scan(workspace)
    expected = [
        ExpectedFinding(
            "typescript", "client.ts", 3, "configuration",
            url="https://regional-payments.example.net/api",
            detection_method="tree_sitter",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
        ),
        ExpectedFinding(
            "typescript", "client.ts", 5, "direct_http",
            url_template="https://regional-payments.example.net/api{url}",
            http_method="POST",
            detection_method="tree_sitter",
            api_classification="THIRD_PARTY_API",
        ),
        ExpectedFinding(
            "typescript", "config.ts", 1, "configuration",
            url="https://regional-payments.example.net/api",
            detection_method="tree_sitter",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
        ),
        ExpectedFinding(
            "typescript", "internal.ts", 1, "direct_http",
            url_template="/api/private",
            http_method="GET",
            detection_method="tree_sitter",
            api_classification="INTERNAL_API",
        ),
        ExpectedFinding(
            "typescript", "internal.ts", 2, "direct_http",
            url="http://localhost:3000/api/local",
            http_method="GET",
            detection_method="tree_sitter",
            api_classification="LOCAL_OR_DEVELOPMENT",
        ),
        ExpectedFinding(
            "typescript", "internal.ts", 3, "direct_http",
            url="https://custom-external.example.org/v1/status",
            http_method="GET",
            detection_method="tree_sitter",
            api_classification="THIRD_PARTY_API",
        ),
        ExpectedFinding(
            "typescript", "payments.ts", 2, "direct_http",
            url="https://regional-payments.example.net/api/v2/payments",
            http_method="GET",
            detection_method="data_flow",
            api_classification="THIRD_PARTY_API",
        ),
        ExpectedFinding(
            "typescript", "payments.ts", 4, "direct_http",
            url="https://regional-payments.example.net/api/v2/refunds",
            http_method="POST",
            detection_method="data_flow",
            api_classification="THIRD_PARTY_API",
        ),
        ExpectedFinding(
            "typescript", "payments.ts", 6, "direct_http",
            url_template="${PAYMENT_ENDPOINT}",
            http_method="GET",
            detection_method="tree_sitter",
            api_classification="UNKNOWN_EXTERNAL",
        ),
        ExpectedFinding(
            "typescript", "sdk.ts", 1, "sdk",
            sdk_name="acme-pay-sdk",
            detection_method="sdk_analysis",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
        ),
        ExpectedFinding(
            "typescript", "sdk.ts", 2, "sdk",
            sdk_name="acme-pay-sdk",
            detection_method="sdk_analysis",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
        ),
        ExpectedFinding(
            "typescript", "sdk.ts", 3, "sdk",
            sdk_name="acme-pay-sdk",
            detection_method="sdk_analysis",
            api_classification="THIRD_PARTY_API",
        ),
        ExpectedFinding(
            "javascript", "package.json", 1, "dependency",
            sdk_name="acme-pay-sdk",
            detection_method="dependency_analysis",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
        ),
        ExpectedFinding(
            "configuration", "service.yaml", 2, "configuration",
            url="https://config-payments.example.org/v2",
            detection_method="config_analysis",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
        ),
    ]
    scores = evaluate_by_technique(report.findings, expected)
    assert scores
    for (language, technique), metrics in scores.items():
        summary = metrics.summary()
        assert metrics.false_negatives == 0, (language, technique, summary)
        assert metrics.false_positives == 0, (language, technique, summary)
        assert metrics.precision == metrics.recall == metrics.f1 == 1.0, (
            language,
            technique,
            summary,
        )
        assert summary["location_accuracy"] == 1.0, (
            language,
            technique,
            summary,
        )
        assert summary["classification_accuracy"] == 1.0, (
            language,
            technique,
            summary,
        )
    assert all(
        "docs.example.org" not in (finding.url or finding.url_template or "")
        for finding in report.findings
    )


def test_previously_missed_cross_file_sdk_benchmark(tmp_path: Path) -> None:
    fixture = Path(__file__).parent / "fixtures" / "benchmark" / "cross-file-sdk"
    workspace = tmp_path / "cross-file-sdk"
    shutil.copytree(fixture, workspace)
    report = RepositoryScanner().scan(workspace)
    expected = [
        ExpectedFinding(
            "typescript", "config.ts", 1, "configuration",
            url="https://payments.example.net",
            detection_method="tree_sitter",
            api_classification="THIRD_PARTY_API",
        ),
        ExpectedFinding(
            "typescript", "client.ts", 3, "configuration",
            url="https://payments.example.net",
            detection_method="tree_sitter",
            api_classification="THIRD_PARTY_API",
        ),
        ExpectedFinding(
            "typescript", "payments.ts", 2, "direct_http",
            url="https://payments.example.net/v1/payments",
            http_method="GET",
            detection_method="data_flow",
            api_classification="THIRD_PARTY_API",
        ),
        ExpectedFinding(
            "javascript", "sdk.js", 1, "sdk",
            sdk_name="acme-pay-sdk",
            detection_method="sdk_analysis",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
        ),
        ExpectedFinding(
            "javascript", "sdk.js", 2, "sdk",
            sdk_name="acme-pay-sdk",
            detection_method="sdk_analysis",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
        ),
        ExpectedFinding(
            "javascript", "sdk.js", 3, "sdk",
            sdk_name="acme-pay-sdk",
            detection_method="sdk_analysis",
            api_classification="THIRD_PARTY_API",
        ),
        ExpectedFinding(
            "javascript", "package.json", 1, "dependency",
            sdk_name="acme-pay-sdk",
            detection_method="dependency_analysis",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
        ),
        ExpectedFinding(
            "configuration", "service.yaml", 2, "configuration",
            url="https://neutral-key.example.net/v1",
            detection_method="config_analysis",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
        ),
    ]
    scores = evaluate_by_technique(report.findings, expected)
    assert all(
        metrics.precision == metrics.recall == metrics.f1 == 1.0
        for metrics in scores.values()
    ), {key: value.summary() for key, value in scores.items()}
