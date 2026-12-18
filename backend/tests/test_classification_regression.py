"""Regression tests for scanner classification / aggregation / metrics.

Fixture findings mirror the shapes the adapters emit on real codebases
(e.g. a Next.js app: useRouter/usePathname/cookies from next/*, genuine
Resend/Supabase SDK calls, env-configured Supabase REST calls, Unsplash
assets in data files, WhatsApp invite links).  One full-workspace test
runs the real RepositoryScanner over a mixed fixture repo.
"""

from pathlib import Path
from typing import Any

from app.agent.finding_classifier import FindingClassifier
from app.scanner import RepositoryScanner
from app.scanner.classification import classify_finding
from app.scanner.integration_intelligence import (
    build_integration_records,
    enrich_integration_findings,
    integration_summary_counts,
    monitoring_eligibility_for,
)
from app.scanner.models import (
    ApiClassification,
    DetectionMethod,
    IntegrationCategory,
    IntegrationType,
    NormalizedFinding,
    ResolutionStatus,
)
from app.scanner.sdk_registry import package_kind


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
    confidence: float = 0.85,
    evidence: dict | None = None,
    api_classification: ApiClassification = ApiClassification.THIRD_PARTY_API,
    resolution_status: ResolutionStatus = ResolutionStatus.CONFIRMED,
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
        resolution_status=resolution_status,
        api_classification=api_classification,
        confidence=confidence,
        evidence=evidence or {},
    )


def _sdk_op(package: str, operation: str, *, file: str = "src/a.ts", line: int = 1, **kw: Any) -> NormalizedFinding:
    return _finding(
        integration_type=IntegrationType.SDK,
        source_file=file,
        line_number=line,
        sdk_name=kw.pop("sdk_name", package),
        sdk_package=package,
        evidence={
            "operation": operation,
            "sdk_usage_level": "operation",
            "pattern": f"client.{operation}(...)",
        },
        **kw,
    )


def _enrich(findings: list[NormalizedFinding]) -> list[NormalizedFinding]:
    return enrich_integration_findings([classify_finding(f) for f in findings])


# --- Framework / utility exclusion -----------------------------------------


def test_package_kind_framework_and_utility() -> None:
    assert package_kind("next/navigation") == "framework"
    assert package_kind("next/server") == "framework"
    assert package_kind("react") == "framework"
    assert package_kind("@angular/core") == "framework"
    assert package_kind("django") == "framework"
    assert package_kind("framer-motion") == "utility"
    assert package_kind("class-variance-authority") == "utility"
    assert package_kind("lodash") == "utility"
    assert package_kind("stripe") is None
    assert package_kind("acme-unknown-sdk") is None
    assert package_kind("axios") is None  # HTTP client, handled as direct HTTP
    assert package_kind(None) is None


def test_framework_navigation_and_cookie_methods_are_not_api_integrations() -> None:
    findings = [
        _sdk_op("next/navigation", "push", file="src/components/login-form.tsx", line=24),
        _sdk_op("next/navigation", "refresh", file="src/components/login-form.tsx", line=25),
        _sdk_op("next/navigation", "startsWith", file="src/components/admin-sidebar.tsx", line=43),
        _sdk_op("next/server", "cookies.set", file="middleware.ts", line=28),
        _sdk_op("next/headers", "cookies", file="src/lib/session.ts", line=5),
    ]
    enriched = _enrich(findings)
    assert {f.integration_category for f in enriched} == {IntegrationCategory.FRAMEWORK}
    assert all(
        f.api_classification == ApiClassification.CONFIGURATION_OR_DOCUMENTATION
        for f in enriched
    )
    records = build_integration_records(enriched)
    assert all(r.category == IntegrationCategory.FRAMEWORK for r in records)
    assert all(r.monitoring_eligibility == "EXCLUDED" for r in records)
    counts = integration_summary_counts(enriched, records)
    assert counts["confirmed_api_integrations"] == 0
    # next/navigation + next/server + next/headers = 3 framework records.
    assert counts["framework_utility_dependencies"] == 3
    assert counts["excluded_findings"] == 5


def test_genuine_sdk_and_framework_usages_coexist() -> None:
    findings = [
        _sdk_op("next/navigation", "push"),
        _sdk_op("resend", "emails.send", sdk_name="Resend", provider_name="Resend"),
        _sdk_op("@supabase/supabase-js", "auth.getUser", sdk_name="Supabase", provider_name="Supabase"),
    ]
    enriched = _enrich(findings)
    records = build_integration_records(enriched)
    api_records = [r for r in records if r.category == IntegrationCategory.API_INTEGRATION]
    assert {r.service_name for r in api_records} == {"Resend", "Supabase"}
    counts = integration_summary_counts(enriched, records)
    assert counts["confirmed_api_integrations"] == 2
    assert counts["active_sdk_integrations"] == 2


# --- Dependency-only / import-only ------------------------------------------


def test_unused_dependency_is_not_an_active_integration() -> None:
    dep = _finding(
        integration_type=IntegrationType.DEPENDENCY,
        source_file="package.json",
        line_number=10,
        sdk_name="twilio",
        sdk_package="twilio",
        evidence={"sdk_usage_level": "dependency_only"},
        api_classification=ApiClassification.CONFIGURATION_OR_DOCUMENTATION,
    )
    imp = _finding(
        integration_type=IntegrationType.SDK,
        source_file="src/mail.ts",
        line_number=1,
        sdk_name="SendGrid",
        sdk_package="@sendgrid/mail",
        provider_name="SendGrid",
        evidence={"sdk_usage_level": "imported"},
        api_classification=ApiClassification.CONFIGURATION_OR_DOCUMENTATION,
    )
    enriched = _enrich([dep, imp])
    assert {f.integration_category for f in enriched} == {IntegrationCategory.EXTERNAL_SDK}
    records = build_integration_records(enriched)
    assert all(r.category == IntegrationCategory.EXTERNAL_SDK for r in records)
    assert all(not r.operations for r in records)
    counts = integration_summary_counts(enriched, records)
    assert counts["confirmed_api_integrations"] == 0
    assert counts["sdk_dependency_only_integrations"] == 2
    # Known provider without operation: identity known, contract missing.
    assert counts["monitorable_integrations"] == 0


# --- Direct HTTP / internal / assets / links / docs --------------------------


def test_direct_http_external_is_api_and_internal_is_not() -> None:
    external = _finding(
        integration_type=IntegrationType.DIRECT_HTTP,
        source_file="src/client.ts",
        line_number=3,
        url="https://payments.example.net/v1/charges",
        http_method="POST",
    )
    internal = _finding(
        integration_type=IntegrationType.DIRECT_HTTP,
        source_file="src/client.ts",
        line_number=9,
        url="/api/users",
        api_classification=ApiClassification.INTERNAL_API,
    )
    enriched = _enrich([external, internal])
    by_file_line = {(f.source_file, f.line_number): f for f in enriched}
    # classify_finding stamps same-origin paths INTERNAL_API.
    internal_classified = classify_finding(internal)
    assert internal_classified.api_classification == ApiClassification.INTERNAL_API
    assert by_file_line[("src/client.ts", 3)].integration_category == IntegrationCategory.API_INTEGRATION
    records = build_integration_records(enriched)
    assert [r.category for r in records] == [IntegrationCategory.API_INTEGRATION]
    assert records[0].operations[0].http_method == "POST"


def test_data_file_assets_and_invite_links_are_not_config_records() -> None:
    asset = _finding(
        integration_type=IntegrationType.CONFIGURATION,
        source_file="src/data/images.ts",
        line_number=48,
        url="https://images.unsplash.com/photo-1572798089532-487718bc9d26?auto=format&fit=crop&w=1400&q=85",
        api_classification=ApiClassification.CONFIGURATION_OR_DOCUMENTATION,
        evidence={"pattern": '"https://images.unsplash.com/photo-..."'},
    )
    link = _finding(
        integration_type=IntegrationType.CONFIGURATION,
        source_file="src/app/contact/page.tsx",
        line_number=18,
        url="https://chat.whatsapp.com/J8q5tERSPSHJPUzzaYtYna?s=qt&p=a&mlu=4",
        api_classification=ApiClassification.CONFIGURATION_OR_DOCUMENTATION,
        evidence={"variable_name": "WHATSAPP_GROUP_URL", "pattern": '"https://chat.whatsapp.com/..."'},
    )
    docs = _finding(
        integration_type=IntegrationType.CONFIGURATION,
        source_file="src/app/layout.tsx",
        line_number=84,
        url="https://schema.org",
        evidence={"pattern": '"@type": "Organization"', "variable_name": "$schema"},
    )
    enriched = _enrich([asset, link, docs])
    cats = {f.source_file: f.integration_category for f in enriched}
    assert cats["src/data/images.ts"] == IntegrationCategory.EXTERNAL_ASSET
    assert cats["src/app/contact/page.tsx"] == IntegrationCategory.EXTERNAL_LINK
    assert cats["src/app/layout.tsx"] == IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION


# --- Aggregation: SDK + HTTP merge, duplicate operations ---------------------


def test_sdk_and_direct_http_evidence_merge_into_one_integration() -> None:
    sdk = _sdk_op(
        "stripe",
        "charges.create",
        sdk_name="Stripe",
        provider_name="Stripe",
        file="src/pay.ts",
        line=10,
    )
    http = _finding(
        integration_type=IntegrationType.DIRECT_HTTP,
        source_file="src/billing.ts",
        line_number=4,
        url="https://api.stripe.com/v1/charges",
        http_method="POST",
        provider_name="Stripe",
    )
    enriched = _enrich([sdk, http])
    keys = {f.integration_key for f in enriched}
    assert keys == {"provider:stripe"}
    records = build_integration_records(enriched)
    assert len(records) == 1
    record = records[0]
    assert record.category == IntegrationCategory.API_INTEGRATION
    assert record.provider_id == "stripe"
    assert record.hostname == "api.stripe.com"
    assert {op.integration_type for op in record.operations} == {"sdk", "direct_http"}
    counts = integration_summary_counts(enriched, records)
    assert counts["confirmed_api_integrations"] == 1
    # One record counts once in each used-integration metric.
    assert counts["active_sdk_integrations"] == 1
    assert counts["direct_http_integrations"] == 1


def test_env_configured_http_correlates_with_sdk_provider() -> None:
    sdk = _sdk_op(
        "@supabase/supabase-js",
        "auth.getUser",
        sdk_name="Supabase",
        provider_name="Supabase",
        file="middleware.ts",
        line=36,
    )
    http = _finding(
        integration_type=IntegrationType.DIRECT_HTTP,
        source_file="src/lib/content.ts",
        line_number=112,
        url=None,
        http_method="GET",
        resolution_status=ResolutionStatus.UNRESOLVED,
        api_classification=ApiClassification.UNKNOWN_EXTERNAL,
        evidence={
            "pattern": "fetch(`${process.env.NEXT_PUBLIC_SUPABASE_URL}/rest/v1/${table}`)",
            "variable_name": "NEXT_PUBLIC_SUPABASE_URL",
        },
    ).model_copy(update={"url_template": "${NEXT_PUBLIC_SUPABASE_URL}/rest/v1/{table}"})
    enriched = _enrich([sdk, http])
    # The dynamic-URL finding stays UNKNOWN at finding level…
    http_enriched = enriched[1]
    assert http_enriched.integration_category == IntegrationCategory.UNKNOWN_EXTERNAL
    assert http_enriched.provider_id == "supabase"
    # …but consolidates into the single Supabase integration record.
    records = build_integration_records(enriched)
    assert len(records) == 1
    assert records[0].category == IntegrationCategory.API_INTEGRATION
    assert records[0].hostname is None
    assert records[0].monitoring_eligibility == "NEEDS_CONTRACT_DISCOVERY"


def test_duplicate_operations_count_once() -> None:
    findings = [
        _sdk_op("resend", "emails.send", sdk_name="Resend", provider_name="Resend", line=61),
        _sdk_op("resend", "emails.send", sdk_name="Resend", provider_name="Resend", line=62),
        _sdk_op("resend", "emails.send", sdk_name="Resend", provider_name="Resend", line=63),
    ]
    enriched = _enrich(findings)
    records = build_integration_records(enriched)
    assert len(records) == 1
    assert len(records[0].operations) == 3  # evidence rows preserved
    counts = integration_summary_counts(enriched, records)
    assert counts["confirmed_api_integrations"] == 1
    assert counts["unique_api_operations"] == 1
    assert counts["raw_evidence_records"] == 3


# --- Eligibility ---------------------------------------------------------------


def test_monitoring_eligibility_rules() -> None:
    api = IntegrationCategory.API_INTEGRATION
    # Host resolved from evidence -> ready.
    assert monitoring_eligibility_for(api, hostname="api.stripe.com", base_url=None, provider_id="stripe", has_sdk=True) == "READY_TO_MONITOR"
    assert monitoring_eligibility_for(api, hostname=None, base_url="https://api.stripe.com", provider_id="stripe", has_sdk=True) == "READY_TO_MONITOR"
    # SDK method / known provider alone NEVER ready without a host.
    assert monitoring_eligibility_for(api, hostname=None, base_url=None, provider_id="stripe", has_sdk=True) == "NEEDS_CONTRACT_DISCOVERY"
    assert monitoring_eligibility_for(api, hostname=None, base_url=None, provider_id=None, has_sdk=True) == "NEEDS_HOST_RESOLUTION"
    assert monitoring_eligibility_for(api, hostname=None, base_url=None, provider_id=None, has_sdk=False) == "NEEDS_USER_REVIEW"
    assert monitoring_eligibility_for(IntegrationCategory.UNKNOWN_EXTERNAL, hostname=None, base_url=None, provider_id=None, has_sdk=False) == "NEEDS_USER_REVIEW"
    for excluded in (
        IntegrationCategory.FRAMEWORK,
        IntegrationCategory.UTILITY_LIBRARY,
        IntegrationCategory.EXTERNAL_ASSET,
        IntegrationCategory.EXTERNAL_LINK,
        IntegrationCategory.CONFIGURATION_OR_DOCUMENTATION,
        IntegrationCategory.INTERNAL_API,
    ):
        assert monitoring_eligibility_for(excluded, hostname="x.example.com", base_url=None, provider_id=None, has_sdk=False) == "EXCLUDED"


def test_unresolved_dynamic_url_is_review_not_ready() -> None:
    finding = _finding(
        integration_type=IntegrationType.DIRECT_HTTP,
        source_file="src/client.ts",
        line_number=7,
        url=None,
        http_method="GET",
        resolution_status=ResolutionStatus.UNRESOLVED,
        api_classification=ApiClassification.UNKNOWN_EXTERNAL,
        evidence={"pattern": "fetch(buildEndpoint(service))"},
    ).model_copy(update={"url_template": "{buildEndpoint(service)}"})
    enriched = _enrich([finding])
    assert enriched[0].integration_category == IntegrationCategory.UNKNOWN_EXTERNAL
    records = build_integration_records(enriched)
    assert records[0].monitoring_eligibility == "NEEDS_USER_REVIEW"
    assert records[0].hostname is None


# --- AI classification validation ----------------------------------------------


class FakeGemini:
    available = True
    model = "fake"

    def __init__(self, decisions: list[dict]) -> None:
        self._decisions = decisions

    def generate_json(self, prompt: str):
        return {"decisions": self._decisions}

    def generate_text(self, prompt: str):
        return None


def test_ai_classifier_downgrades_but_never_promotes_or_invents() -> None:
    findings = [
        _sdk_op("next/navigation", "push", sdk_name="next/navigation"),
        _sdk_op("mystery-pkg", "doThing", sdk_name="mystery-pkg"),
    ]
    enriched = _enrich(findings)
    # Deterministic: framework already excluded; mystery SDK is an API.
    assert enriched[0].integration_category == IntegrationCategory.FRAMEWORK
    assert enriched[1].integration_category == IntegrationCategory.API_INTEGRATION
    keys = {f.integration_key: f for f in enriched}
    gemini = FakeGemini(
        [
            # try to promote the framework group -> must be rejected
            {"integration_key": keys["sdk:next/navigation"].integration_key, "category": "API_INTEGRATION", "reason": "looks like an API"},
            # correctly downgrade the mystery package -> accepted
            {"integration_key": keys["sdk:mystery-pkg"].integration_key, "category": "UTILITY_LIBRARY", "reason": "generic helper"},
            # invented key -> dropped
            {"integration_key": "sdk:does-not-exist", "category": "FRAMEWORK", "reason": "x"},
            # invalid category -> dropped
            {"integration_key": keys["sdk:mystery-pkg"].integration_key, "category": "BANANA", "reason": "x"},
        ]
    )
    applied = FindingClassifier(gemini).apply(enriched)
    by_package = {f.sdk_package: f for f in applied}
    assert by_package["next/navigation"].integration_category == IntegrationCategory.FRAMEWORK
    assert by_package["mystery-pkg"].integration_category == IntegrationCategory.UTILITY_LIBRARY
    assert "AI classification" in (by_package["mystery-pkg"].classification_reason or "")


def test_ai_classifier_unavailable_keeps_deterministic() -> None:
    class Down:
        available = False

        def generate_json(self, prompt):
            return None

        def generate_text(self, prompt):
            return None

    enriched = _enrich([_sdk_op("stripe", "charges.create", sdk_name="Stripe", provider_name="Stripe")])
    applied = FindingClassifier(Down()).apply(enriched)
    assert applied[0].integration_category == IntegrationCategory.API_INTEGRATION


# --- Full-workspace scanner fixture -------------------------------------------


def test_real_workspace_mixed_framework_and_apis(tmp_path: Path) -> None:
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "nav.tsx").write_text(
        'import { useRouter, usePathname } from "next/navigation";\n'
        "export function Nav() {\n"
        "  const router = useRouter();\n"
        "  const pathname = usePathname();\n"
        "  const active = pathname.startsWith('/admin');\n"
        "  router.push('/login');\n"
        "  router.refresh();\n"
        "  return null;\n"
        "}\n",
        encoding="utf-8",
    )
    (workspace / "src" / "pay.ts").write_text(
        'import Stripe from "stripe";\n'
        "const stripe = new Stripe('sk_test');\n"
        "await stripe.charges.create({ amount: 100 });\n"
        'await fetch("https://api.stripe.com/v1/refunds", { method: "POST" });\n',
        encoding="utf-8",
    )
    (workspace / "src" / "media.ts").write_text(
        'export const IMG = "https://images.unsplash.com/photo-123.jpg?w=800";\n'
        'export const GROUP = "https://chat.whatsapp.com/invite/abc";\n'
        'export const SCHEMA = "https://schema.org";\n',
        encoding="utf-8",
    )
    (workspace / "middleware.ts").write_text(
        'import { cookies } from "next/headers";\n'
        "export async function middleware() {\n"
        "  const store = cookies();\n"
        "  store.set('session', 'x');\n"
        "}\n",
        encoding="utf-8",
    )

    report = RepositoryScanner().scan(workspace)
    api_records = [
        r for r in report.integrations if r.category == IntegrationCategory.API_INTEGRATION
    ]
    # Exactly one logical Stripe integration (SDK + direct HTTP merged).
    assert len(api_records) == 1
    assert api_records[0].provider_id == "stripe"
    assert api_records[0].hostname == "api.stripe.com"
    assert api_records[0].monitoring_eligibility == "READY_TO_MONITOR"
    op_types = {op.integration_type for op in api_records[0].operations}
    assert op_types == {"sdk", "direct_http"}
    # No framework record is a confirmed API.
    assert all(
        r.category != IntegrationCategory.API_INTEGRATION
        for r in report.integrations
        if (r.sdk_name or "").startswith("next")
    )
    counts = integration_summary_counts(report.findings, report.integrations)
    assert counts["framework_utility_dependencies"] >= 1
    assert counts["external_asset_providers"] >= 1
    assert report.api_integrations == 1
    # The nav file contributes no API_INTEGRATION finding.
    assert not any(
        f.source_file.endswith("nav.tsx")
        and f.integration_category == IntegrationCategory.API_INTEGRATION
        for f in report.findings
    )
