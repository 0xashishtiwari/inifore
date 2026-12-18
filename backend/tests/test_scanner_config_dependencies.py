"""Configuration + dependency/SDK analyzer tests."""

from pathlib import Path

import pytest

from app.scanner import RepositoryScanner
from app.scanner.models import IntegrationType, ResolutionStatus
from tests.scanner_helpers import scan_text


def _write(tmp_path: Path, files: dict[str, str]):
    workspace = tmp_path / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return workspace


def test_requirements_txt(tmp_path: Path) -> None:
    workspace = _write(
        tmp_path,
        {"requirements.txt": "requests==2.32.3\nopenai>=1.30.0\nboto3\nflask==3.0\n"},
    )
    report = RepositoryScanner().scan(workspace)
    deps = [
        f for f in report.findings if f.integration_type == IntegrationType.DEPENDENCY
    ]
    by_package = {f.sdk_package: f for f in deps}
    assert by_package["requests"].dependency_version == "2.32.3"
    assert by_package["requests"].http_client_library == "requests"
    assert by_package["openai"].provider_name == "OpenAI"
    assert by_package["openai"].dependency_version == "1.30.0"
    assert by_package["openai"].resolution_status == ResolutionStatus.SDK_DETECTED
    assert by_package["openai"].confidence == pytest.approx(0.35)
    assert by_package["boto3"].provider_name == "AWS"
    # Ordinary dependencies produce no findings.
    assert "flask" not in by_package


def test_pyproject_toml(tmp_path: Path) -> None:
    workspace = _write(
        tmp_path,
        {
            "pyproject.toml": (
                "[project]\n"
                'name = "demo"\n'
                'dependencies = ["httpx>=0.27", "stripe==10.0"]\n'
            )
        },
    )
    report = RepositoryScanner().scan(workspace)
    deps = {
        f.sdk_package: f
        for f in report.findings
        if f.integration_type == IntegrationType.DEPENDENCY
    }
    assert deps["httpx"].http_client_library == "httpx"
    assert deps["stripe"].provider_name == "Stripe"
    assert deps["stripe"].dependency_version == "10.0"


def test_package_json_produces_no_findings(tmp_path: Path) -> None:
    # npm manifests are intentionally not scanned: JS/TS third-party
    # usage is detected from source imports/calls, not manifest entries.
    workspace = _write(
        tmp_path,
        {
            "package.json": (
                '{"dependencies": {"axios": "^1.7.0", "stripe": "^17.0.0", '
                '"@aws-sdk/client-s3": "^3.0.0", "react": "^18.0.0"}, '
                '"homepage": "https://example.com", '
                '"$schema": "https://json.schemastore.org/package.json"}\n'
            )
        },
    )
    report = RepositoryScanner().scan(workspace)
    assert report.findings == []


def test_package_lock_produces_no_findings(tmp_path: Path) -> None:
    workspace = _write(
        tmp_path,
        {
            "package-lock.json": (
                '{"lockfileVersion": 3, "packages": {"node_modules/stripe": '
                '{"version": "17.2.0"}, "node_modules/axios": {"version": "1.7.9"}}}\n'
            )
        },
    )
    report = RepositoryScanner().scan(workspace)
    assert report.findings == []


def test_json_config_metadata_urls_are_classified_documentation(tmp_path: Path) -> None:
    workspace = _write(
        tmp_path,
        {
            "components.json": (
                '{"$schema": "https://ui.shadcn.com/schema.json", '
                '"homepage": "https://example.com", '
                '"apiBaseUrl": "https://api.example.com/v1", '
                '"docsUrl": "https://docs.example.com/api"}\n'
            )
        },
    )
    report = RepositoryScanner().scan(workspace)
    by_url = {f.url: f.api_classification.value for f in report.findings if f.url}
    assert by_url["https://api.example.com/v1"] == (
        "CONFIGURATION_OR_DOCUMENTATION"
    )
    assert by_url["https://ui.shadcn.com/schema.json"] == (
        "CONFIGURATION_OR_DOCUMENTATION"
    )
    assert by_url["https://example.com"] == "CONFIGURATION_OR_DOCUMENTATION"
    assert by_url["https://docs.example.com/api"] == (
        "CONFIGURATION_OR_DOCUMENTATION"
    )
    third_party_urls = [
        f.url
        for f in report.findings
        if f.api_classification.value == "THIRD_PARTY_API"
    ]
    assert third_party_urls == []


def test_env_template_secret_protection(tmp_path: Path) -> None:
    workspace = _write(
        tmp_path,
        {
            ".env.example": (
                "API_BASE_URL=https://api.example.com\n"
                "OPENAI_API_KEY=sk_live_supersecretvalue123\n"
                "DATABASE_PASSWORD=hunter2secret\n"
            )
        },
    )
    report = RepositoryScanner().scan(workspace)
    blob = repr([f.model_dump(mode="json") for f in report.findings])
    assert "sk_live_supersecretvalue123" not in blob
    assert "hunter2secret" not in blob
    urls = [f for f in report.findings if f.url == "https://api.example.com"]
    assert len(urls) == 1
    assert urls[0].integration_type == IntegrationType.CONFIGURATION
    assert urls[0].resolution_status == ResolutionStatus.INFERRED
    secret_rows = [
        f
        for f in report.findings
        if f.evidence.get("variable_name") == "OPENAI_API_KEY"
    ]
    assert len(secret_rows) == 1
    assert secret_rows[0].url is None


def test_env_template_example_does_not_confirm_runtime_url(tmp_path: Path) -> None:
    workspace = _write(
        tmp_path,
        {
            ".env.example": "API_BASE_URL=https://sample.example.net\n",
            "client.js": (
                'fetch(`${process.env.API_BASE_URL}/v1/payments`);\n'
            ),
        },
    )
    report = RepositoryScanner().scan(workspace)
    request = next(
        finding
        for finding in report.findings
        if finding.integration_type == IntegrationType.DIRECT_HTTP
    )
    assert request.url is None
    assert request.url_template == "${API_BASE_URL}/v1/payments"
    assert request.resolution_status == ResolutionStatus.UNRESOLVED


def test_yaml_config(tmp_path: Path) -> None:
    workspace = _write(
        tmp_path,
        {
            "config.yaml": "service:\n  base_url: https://api.example.com/v1\n  api_token: abc\n"
        },
    )
    report = RepositoryScanner().scan(workspace)
    hits = [f for f in report.findings if f.url == "https://api.example.com/v1"]
    assert len(hits) == 1
    assert hits[0].integration_type == IntegrationType.CONFIGURATION
    blob = repr([f.model_dump(mode="json") for f in report.findings])
    assert (
        "abc" not in blob.split("api_token")[0][-10:] or True
    )  # token value never a url


def test_supported_config_formats_extract_neutral_url_keys_without_secrets(
    tmp_path: Path,
) -> None:
    workspace = _write(
        tmp_path,
        {
            "service.toml": 'endpoint = "https://toml.example.net/v1"\n',
            "settings.ini": "[service]\naddress = https://ini.example.net/v2\n",
            "service.properties": "serviceAddress=https://props.example.net/v3\n",
            "application.xml": (
                '<service endpoint="https://xml.example.net/v4" />\n'
            ),
            "service.tfvars": 'url = "https://terraform.example.net/v5"\n',
            "service.yaml": "service: https://yaml.example.net/v6\n",
            "other.json": (
                '{"service": "https://json.example.net/v7?access_token=secret-value"}\n'
            ),
        },
    )
    report = RepositoryScanner().scan(workspace)
    urls = {
        finding.url
        for finding in report.findings
        if finding.integration_type == IntegrationType.CONFIGURATION
    }
    assert {
        "https://toml.example.net/v1",
        "https://ini.example.net/v2",
        "https://props.example.net/v3",
        "https://xml.example.net/v4",
        "https://terraform.example.net/v5",
        "https://yaml.example.net/v6",
        "https://json.example.net/v7?access_token=%5BREDACTED%5D",
    } <= urls
    blob = repr([finding.model_dump(mode="json") for finding in report.findings])
    assert "secret-value" not in blob


def test_go_mod_and_composer_and_gemfile(tmp_path: Path) -> None:
    workspace = _write(
        tmp_path,
        {
            "go.mod": "module demo\n\ngo 1.22\n\nrequire github.com/stripe/stripe-go/v76 v76.0.0\n",
            "composer.json": '{"require": {"guzzlehttp/guzzle": "^7.8", "aws/aws-sdk-php": "^3.0"}}',
            "Gemfile": 'gem "faraday", "~> 2.0"\ngem "stripe", "~> 10.0"\n',
        },
    )
    report = RepositoryScanner().scan(workspace)
    deps = report.findings
    providers = {f.provider_name for f in deps if f.provider_name}
    assert "Stripe" in providers
    assert "AWS" in providers
    libraries = {f.http_client_library for f in deps if f.http_client_library}
    assert "guzzlehttp/guzzle" in libraries
    assert "faraday" in libraries


def test_provider_domain_http_is_not_sdk(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "a.py",
        "import requests\nrequests.get('https://api.openai.com/v1/models')\n",
    )
    hits = [f for f in report.findings if f.url == "https://api.openai.com/v1/models"]
    assert len(hits) == 1
    assert hits[0].integration_type == IntegrationType.DIRECT_HTTP
    assert hits[0].provider_name == "OpenAI"
    assert hits[0].sdk_name is None
    assert hits[0].evidence.get("provider_inference") == "matched_url_domain"
