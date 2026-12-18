from pathlib import Path

from app.scanner import RepositoryScanner
from app.scanner.classification import classify_finding
from app.scanner.integration_intelligence import (
    build_integration_records,
    enrich_integration_findings,
    integration_summary_counts,
)
from app.scanner.models import (
    ApiClassification,
    DetectionMethod,
    IntegrationCategory,
    IntegrationType,
    NormalizedFinding,
    ResolutionStatus,
)


def _finding(
    *,
    integration_type: IntegrationType,
    source_file: str,
    line_number: int,
    url: str | None = None,
    sdk_name: str | None = None,
    sdk_package: str | None = None,
    provider_name: str | None = None,
    http_method: str | None = None,
    confidence: float = 0.9,
    evidence: dict | None = None,
) -> NormalizedFinding:
    return NormalizedFinding(
        integration_type=integration_type,
        language="typescript",
        provider_name=provider_name,
        url=url,
        url_template=url,
        http_method=http_method,
        sdk_name=sdk_name,
        sdk_package=sdk_package,
        source_file=source_file,
        line_number=line_number,
        detection_method=DetectionMethod.SDK_ANALYSIS,
        resolution_status=ResolutionStatus.CONFIRMED,
        confidence=confidence,
        evidence=evidence or {},
    )


def test_sdk_operations_group_once_and_unused_dependency_stays_inactive() -> None:
    findings = [
        _finding(
            integration_type=IntegrationType.DEPENDENCY,
            source_file="package.json",
            line_number=2,
            sdk_name="unused-mailer",
            sdk_package="unused-mailer",
        ),
        _finding(
            integration_type=IntegrationType.SDK,
            source_file="src/mail.ts",
            line_number=1,
            sdk_name="Mail SDK",
            sdk_package="@example/mail",
            provider_name="Example Mail",
            evidence={"sdk_usage_level": "imported"},
        ),
        _finding(
            integration_type=IntegrationType.SDK,
            source_file="src/mail.ts",
            line_number=4,
            sdk_name="Mail SDK",
            sdk_package="@example/mail",
            provider_name="Example Mail",
            confidence=0.72,
            evidence={
                "operation": "emails.send",
                "sdk_usage_level": "operation",
                "pattern": "client.emails.send(message)",
            },
        ),
        _finding(
            integration_type=IntegrationType.SDK,
            source_file="src/mail.ts",
            line_number=8,
            sdk_name="Mail SDK",
            sdk_package="@example/mail",
            provider_name="Example Mail",
            evidence={
                "operation": "emails.deliver",
                "sdk_usage_level": "operation",
                "pattern": "client.emails.deliver(message)",
            },
        ),
    ]
    classified = [
        classify_finding(finding, first_party_domains=()) for finding in findings
    ]
    enriched = enrich_integration_findings(classified)
    records = build_integration_records(enriched)
    counts = integration_summary_counts(enriched, records)

    active = next(record for record in records if record.service_name == "Example Mail")
    assert active.category == IntegrationCategory.API_INTEGRATION
    assert len(active.operations) == 2
    assert active.application_features == ["email"]
    assert counts["confirmed_api_integrations"] == 1
    assert counts["sdk_integrations_used"] == 1
    assert counts["unused_sdk_dependencies"] == 1
    assert all(op.source_file == "src/mail.ts" for op in active.operations)


def test_references_are_not_promoted_to_api_and_direct_http_is() -> None:
    asset = _finding(
        integration_type=IntegrationType.CONFIGURATION,
        source_file="src/page.html",
        line_number=1,
        url="https://media.example.net/banner.webp",
        evidence={"pattern": '<img src="https://media.example.net/banner.webp">'},
    )
    schema = _finding(
        integration_type=IntegrationType.CONFIGURATION,
        source_file="config.json",
        line_number=1,
        url="https://schemas.example.org/app.json",
        evidence={"variable_name": "$schema", "pattern": '"$schema": "schema URL"'},
    )
    link = _finding(
        integration_type=IntegrationType.CONFIGURATION,
        source_file="src/invite.html",
        line_number=2,
        url="https://chat.example.org/invite/abc",
        evidence={"pattern": '<a href="https://chat.example.org/invite/abc">Join</a>'},
    )
    request = _finding(
        integration_type=IntegrationType.DIRECT_HTTP,
        source_file="src/client.ts",
        line_number=12,
        url="https://unknown-payments.example.net/v1/charges",
        http_method="POST",
        evidence={
            "pattern": 'fetch("https://unknown-payments.example.net/v1/charges")'
        },
    )
    enriched = enrich_integration_findings(
        [classify_finding(item) for item in (asset, schema, link, request)]
    )
    categories = {
        finding.source_file: finding.integration_category for finding in enriched
    }

    assert categories["src/page.html"] == IntegrationCategory.EXTERNAL_ASSET
    assert (
        categories["config.json"] == IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION
    )
    assert categories["src/invite.html"] == IntegrationCategory.EXTERNAL_LINK
    assert categories["src/client.ts"] == IntegrationCategory.API_INTEGRATION
    assert all(
        finding.api_classification != ApiClassification.THIRD_PARTY_API
        for finding in enriched
        if finding.source_file != "src/client.ts"
    )


def test_unresolved_request_is_unknown_not_invented_api() -> None:
    request = _finding(
        integration_type=IntegrationType.DIRECT_HTTP,
        source_file="src/client.ts",
        line_number=4,
        url="{buildEndpoint(service)}",
        confidence=0.4,
        evidence={"pattern": "fetch(buildEndpoint(service))"},
    ).model_copy(
        update={
            "url": None,
            "url_template": "{buildEndpoint(service)}",
            "resolution_status": ResolutionStatus.UNRESOLVED,
        }
    )
    classified = enrich_integration_findings([classify_finding(request)])
    records = build_integration_records(classified)
    counts = integration_summary_counts(classified, records)

    assert classified[0].integration_category == IntegrationCategory.UNKNOWN_EXTERNAL
    assert classified[0].api_classification == ApiClassification.UNKNOWN_EXTERNAL
    assert records[0].hostname is None
    assert records[0].importance.value == "UNKNOWN"
    assert records[0].unresolved_items == ["src/client.ts:4"]
    assert counts["confirmed_api_integrations"] == 0
    assert counts["unknown_external_findings"] == 1


def test_importance_and_confidence_are_independent() -> None:
    checkout = _finding(
        integration_type=IntegrationType.SDK,
        source_file="src/checkout.ts",
        line_number=20,
        sdk_name="Payments SDK",
        sdk_package="unknown-payments-sdk",
        provider_name="Unknown Payments",
        confidence=0.62,
        evidence={
            "operation": "checkout.create",
            "sdk_usage_level": "operation",
            "pattern": "client.checkout.create(session)",
        },
    )
    classified = classify_finding(checkout)
    enriched = enrich_integration_findings([classified])
    record = build_integration_records(enriched)[0]

    assert record.category == IntegrationCategory.API_INTEGRATION
    assert record.application_features == ["payments"]
    assert record.importance.value == "HIGH"
    assert record.confidence == 0.62


def test_real_source_separates_request_assets_links_and_schema(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "client.py").write_text(
        "import requests\nrequests.post('https://payments.example.net/v1/charges')\n",
        encoding="utf-8",
    )
    (workspace / "index.html").write_text(
        '<img src="https://cdn.example.net/banner.webp">\n'
        '<a href="https://social.example.net/invite/abc">Join</a>\n',
        encoding="utf-8",
    )
    (workspace / "settings.json").write_text(
        '{"$schema": "https://schemas.example.org/app.json"}\n',
        encoding="utf-8",
    )

    report = RepositoryScanner().scan(workspace)
    categories = {
        finding.url: finding.integration_category
        for finding in report.findings
        if finding.url
    }

    assert (
        categories["https://payments.example.net/v1/charges"]
        == IntegrationCategory.API_INTEGRATION
    )
    assert (
        categories["https://cdn.example.net/banner.webp"]
        == IntegrationCategory.EXTERNAL_ASSET
    )
    assert (
        categories["https://social.example.net/invite/abc"]
        == IntegrationCategory.EXTERNAL_LINK
    )
    assert (
        categories["https://schemas.example.org/app.json"]
        == IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION
    )


def test_real_sdk_operations_group_under_one_service(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "mail.ts").write_text(
        'import { Resend } from "resend";\n'
        "const client = new Resend(process.env.RESEND_API_KEY);\n"
        "await client.emails.send({ to: recipient });\n"
        "await client.emails.send({ to: anotherRecipient });\n",
        encoding="utf-8",
    )

    report = RepositoryScanner().scan(workspace)
    active = [
        record
        for record in report.integrations
        if record.category == IntegrationCategory.API_INTEGRATION
    ]

    assert len(active) == 1
    assert active[0].service_name.lower() == "resend"
    assert len(active[0].operations) == 2
    assert active[0].application_features == ["email"]
    assert report.sdk_integrations_used == 1
    assert all(operation.source_file == "mail.ts" for operation in active[0].operations)


def test_unknown_sdk_package_is_detected_from_source_usage(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "client.ts").write_text(
        'import { AcmeClient } from "acme-unknown-sdk";\n'
        "const client = new AcmeClient();\n"
        "await client.billing.createInvoice({});\n",
        encoding="utf-8",
    )

    report = RepositoryScanner().scan(workspace)
    active = [
        record
        for record in report.integrations
        if record.category == IntegrationCategory.API_INTEGRATION
    ]

    assert len(active) == 1
    assert active[0].service_name == "acme-unknown-sdk"
    assert [operation.operation for operation in active[0].operations] == [
        "billing.createInvoice"
    ]
    assert active[0].hostname is None
    assert active[0].operations[0].endpoint is None
    assert active[0].application_features == ["unknown"]
    assert active[0].importance.value == "UNKNOWN"
