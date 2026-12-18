"""Endpoint classification regression tests (spec §10 examples)."""

from pathlib import Path

import pytest

from app.scanner import RepositoryScanner
from app.scanner.classification import classify_finding
from app.scanner.models import (
    ApiClassification,
    DetectionMethod,
    IntegrationType,
    NormalizedFinding,
    ResolutionStatus,
)
from tests.scanner_helpers import scan_text


def _finding(
    url: str | None = None,
    template: str | None = None,
    *,
    integration_type: IntegrationType = IntegrationType.DIRECT_HTTP,
    resolution: ResolutionStatus = ResolutionStatus.CONFIRMED,
    evidence: dict | None = None,
) -> NormalizedFinding:
    return NormalizedFinding(
        integration_type=integration_type,
        language="python",
        url=url,
        url_template=template or url,
        source_file="app.py",
        line_number=1,
        detection_method=DetectionMethod.URL_EXTRACTION,
        resolution_status=resolution,
        evidence=evidence or {},
    )


@pytest.mark.parametrize(
    "finding,expected,hostname,path",
    [
        (
            _finding(template="/api/admin/documents"),
            ApiClassification.INTERNAL_API,
            None,
            "/api/admin/documents",
        ),
        (
            _finding(template="/api/admin/stories"),
            ApiClassification.INTERNAL_API,
            None,
            "/api/admin/stories",
        ),
        (
            _finding(template="/api/admin/events"),
            ApiClassification.INTERNAL_API,
            None,
            "/api/admin/events",
        ),
        (
            _finding(template="/api/admin/gallery"),
            ApiClassification.INTERNAL_API,
            None,
            "/api/admin/gallery",
        ),
        (
            _finding(url="https://api.stripe.com/v1/customers"),
            ApiClassification.THIRD_PARTY_API,
            "api.stripe.com",
            "/v1/customers",
        ),
        (
            _finding(url="https://api.openai.com/v1/responses"),
            ApiClassification.THIRD_PARTY_API,
            "api.openai.com",
            "/v1/responses",
        ),
        (
            # Unknown custom domain: discoverable without any registry.
            _finding(url="https://custom-payment-service.example.net/v2/payments"),
            ApiClassification.THIRD_PARTY_API,
            "custom-payment-service.example.net",
            "/v2/payments",
        ),
        (
            _finding(url="http://localhost:8000/api/users"),
            ApiClassification.LOCAL_OR_DEVELOPMENT,
            "localhost",
            "/api/users",
        ),
        (
            _finding(
                url="https://ui.shadcn.com/schema.json",
                integration_type=IntegrationType.CONFIGURATION,
                evidence={"variable_name": "$schema"},
            ),
            ApiClassification.CONFIGURATION_OR_DOCUMENTATION,
            "ui.shadcn.com",
            "/schema.json",
        ),
        (
            _finding(
                template="{buildEndpoint(service, resource)}",
                resolution=ResolutionStatus.UNRESOLVED,
            ),
            ApiClassification.UNKNOWN_EXTERNAL,
            None,
            "{buildEndpoint(service, resource)}",
        ),
        (
            # npm tarball artifacts from lockfiles are not API endpoints.
            _finding(
                url="https://registry.npmjs.org/accepts/-/accepts-2.0.0.tgz",
                integration_type=IntegrationType.CONFIGURATION,
            ),
            ApiClassification.CONFIGURATION_OR_DOCUMENTATION,
            "registry.npmjs.org",
            "/accepts/-/accepts-2.0.0.tgz",
        ),
    ],
)
def test_classification_examples(finding, expected, hostname, path) -> None:
    classified = classify_finding(finding)
    assert classified.api_classification == expected
    assert classified.hostname == hostname
    assert classified.endpoint_path == path
    assert classified.classification_reason


def test_unresolved_service_url_template_stays_unknown() -> None:
    finding = _finding(
        template="${NEXT_PUBLIC_SUPABASE_URL}/rest/v1/items",
        resolution=ResolutionStatus.UNRESOLVED,
    )
    classified = classify_finding(finding)
    assert classified.api_classification == ApiClassification.UNKNOWN_EXTERNAL
    # A variable name alone does not establish an external service.
    bare = _finding(template="{url}", resolution=ResolutionStatus.UNRESOLVED)
    assert (
        classify_finding(bare).api_classification == ApiClassification.UNKNOWN_EXTERNAL
    )


def test_env_indirection_preserves_service_url_provenance(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "content.ts",
        "const url = process.env.NEXT_PUBLIC_SUPABASE_URL;\n"
        "fetch(`${url}/rest/v1/items?select=*`);\n",
    )
    hits = [f for f in report.findings if f.integration_type.value == "direct_http"]
    assert len(hits) == 1
    assert "NEXT_PUBLIC_SUPABASE_URL" in (hits[0].url_template or "")
    assert hits[0].api_classification == ApiClassification.UNKNOWN_EXTERNAL

    py_report = scan_text(
        tmp_path,
        "svc.py",
        "import os, requests\n"
        'PAYMENTS_URL = os.getenv("PAYMENTS_URL")\n'
        'requests.post(PAYMENTS_URL + "/v2/payments")\n',
    )
    py_hits = [
        f
        for f in py_report.findings
        if f.integration_type.value == "direct_http" and f.source_file == "svc.py"
    ]
    assert len(py_hits) == 1
    assert py_hits[0].api_classification == ApiClassification.UNKNOWN_EXTERNAL


def test_first_party_domain_classifies_internal() -> None:
    finding = _finding(url="https://app.example.com/api/users")
    classified = classify_finding(finding, first_party_domains={"app.example.com"})
    assert classified.api_classification == ApiClassification.INTERNAL_API
    # Without the configured domain the same host is external: domain
    # resemblance alone never makes a host internal.
    assert (
        classify_finding(finding).api_classification
        == ApiClassification.THIRD_PARTY_API
    )


def test_resolved_base_url_endpoint_parts() -> None:
    finding = _finding(url="https://payments.example.net:8443/v1/transactions?x=1")
    classified = classify_finding(finding)
    assert classified.api_classification == ApiClassification.THIRD_PARTY_API
    assert classified.hostname == "payments.example.net"
    assert classified.endpoint_path == "/v1/transactions"
    assert classified.base_url == "https://payments.example.net:8443"


def test_scanner_mixed_workspace_third_party_subset(tmp_path: Path) -> None:
    workspace = tmp_path / "ws"
    workspace.mkdir()
    (workspace / "app.ts").write_text(
        'fetch("/api/admin/documents");\n'
        'fetch("https://custom-payment-service.example.net/v2/payments");\n'
        'fetch("http://localhost:8000/api/users");\n',
        encoding="utf-8",
    )
    (workspace / "svc.py").write_text(
        "import requests\n"
        "requests.post('https://custom-payment-service.example.net/v2/payments')\n"
        "requests.get('https://api.stripe.com/v1/customers')\n"
        "requests.get('https://ui.shadcn.com/schema.json')\n",
        encoding="utf-8",
    )
    (workspace / "components.json").write_text(
        '{"$schema": "https://ui.shadcn.com/schema.json"}\n', encoding="utf-8"
    )
    report = RepositoryScanner().scan(workspace)

    third_party = {
        (f.url or f.url_template)
        for f in report.findings
        if f.api_classification == ApiClassification.THIRD_PARTY_API
    }
    assert "https://custom-payment-service.example.net/v2/payments" in third_party
    assert "https://api.stripe.com/v1/customers" in third_party
    assert "/api/admin/documents" not in third_party

    by_url = {f.url or f.url_template: f for f in report.findings}
    assert (
        by_url["/api/admin/documents"].api_classification
        == ApiClassification.INTERNAL_API
    )
    assert (
        by_url["http://localhost:8000/api/users"].api_classification
        == ApiClassification.LOCAL_OR_DEVELOPMENT
    )
    # The schema URL from components.json is documentation, never an
    # endpoint; the same URL fetched via requests IS an outbound call.
    schema_rows = [
        f
        for f in report.findings
        if (f.url or "") == "https://ui.shadcn.com/schema.json"
    ]
    assert {f.api_classification for f in schema_rows} == {
        ApiClassification.CONFIGURATION_OR_DOCUMENTATION,
        ApiClassification.THIRD_PARTY_API,
    }
    assert report.classification_counts["THIRD_PARTY_API"] >= 3
    assert report.classification_counts["INTERNAL_API"] == 1


def test_unresolved_dynamic_url_not_promoted(tmp_path: Path) -> None:
    report = scan_text(
        tmp_path,
        "dyn.ts",
        "declare function buildEndpoint(s: string, r: string): string;\n"
        'fetch(buildEndpoint("billing", "invoices"));\n',
    )
    assert report.findings
    assert all(
        f.api_classification == ApiClassification.UNKNOWN_EXTERNAL
        for f in report.findings
    )
    assert report.third_party_findings == 0
    assert report.unresolved_findings == len(report.findings)
    assert all(f.url is None for f in report.findings)
