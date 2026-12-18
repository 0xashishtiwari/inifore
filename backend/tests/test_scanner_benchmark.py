"""Cross-language scanner benchmark over labeled fixture repositories.

Expectations live in tests/fixtures/benchmark/expectations.json and are
shared with scripts/benchmark_scanner.py.  Metrics are computed from the
labels (integration-level precision/recall), never copied from observed
output.
"""

from app.agent.finding_classifier import FindingClassifier
from app.scanner.models import IntegrationCategory
from tests.benchmark_harness import evaluate, load_expectations, scan_fixture

EXPECTATIONS = load_expectations()


def test_benchmark_fixtures_precision_recall_and_eligibility() -> None:
    totals = {"tp": 0, "fp": 0, "fn": 0, "expected": 0, "predicted": 0}
    for name, expected in EXPECTATIONS.items():
        report = scan_fixture(name)
        metrics = evaluate(report, expected)

        assert metrics["fp"] == 0, (name, metrics["false_positives"])
        assert metrics["fn"] == 0, name
        assert metrics["precision"] == 1.0, name
        assert metrics["recall"] == 1.0, name
        # Eligibility: every checked expectation correct, and the global
        # invariant holds (no READY_TO_MONITOR without a host).
        assert metrics["eligibility_correct"] == metrics["eligibility_checked"], name
        assert metrics["ready_without_host"] == [], name
        # Category separation: expected non-API categories are present
        # as their own records, not folded into confirmed APIs.
        present = set(metrics["categories_present"])
        for category in expected.get("expected_categories_present") or []:
            assert category in present, (name, category, present)
        assert metrics["unknown_present"] is bool(expected.get("expected_unknown_present")), name
        # Identity-level detection for tier-2 SDKs whose operations the
        # generic adapters do not track (documented limitation).
        for item in metrics["detected_not_confirmed"]:
            assert item["detected"] is True, (name, item)

        totals["tp"] += metrics["tp"]
        totals["fp"] += metrics["fp"]
        totals["fn"] += metrics["fn"]
        totals["expected"] += metrics["expected_confirmed"]
        totals["predicted"] += metrics["confirmed_records"]

    assert totals["expected"] == 12
    assert totals["predicted"] == 12
    assert totals["tp"] == 12 and totals["fp"] == 0 and totals["fn"] == 0


def test_benchmark_grouping_consolidates_same_service() -> None:
    # TypeScript: Supabase SDK + env-URL REST = one record, two op types.
    report = scan_fixture("typescript-next")
    supabase = [
        r for r in report.integrations if r.provider_id == "supabase"
    ]
    assert len(supabase) == 1
    assert {op.integration_type for op in supabase[0].operations} == {"sdk", "direct_http"}

    # Java: RestTemplate + HttpClient + WebClient to one host = one
    # confirmed record (the WebClient base-URL config finding is a
    # separate excluded record, by design).
    report = scan_fixture("java-spring")
    bizbank = [
        r
        for r in report.integrations
        if r.hostname == "api.bizbank.example"
        and r.category == IntegrationCategory.API_INTEGRATION
    ]
    assert len(bizbank) == 1

    # PHP: Guzzle + Laravel Http facade to one host = one record.
    report = scan_fixture("php-laravel")
    biz = [r for r in report.integrations if r.hostname == "api.biz.example"]
    assert biz and all(r.category == IntegrationCategory.API_INTEGRATION for r in biz)

    # JavaScript: cross-file axios instance resolves to its base host
    # (the axios.create config finding is a separate excluded record).
    report = scan_fixture("javascript-express")
    inventory = [
        r
        for r in report.integrations
        if r.hostname == "inventory.example.com"
        and r.category == IntegrationCategory.API_INTEGRATION
    ]
    assert len(inventory) == 1
    assert inventory[0].monitoring_eligibility == "READY_TO_MONITOR"


def test_benchmark_no_framework_api_records_anywhere() -> None:
    framework_packages = ("next/", "next", "react", "express", "django", "flask", "spring", "mux", "rails")
    for name in EXPECTATIONS:
        report = scan_fixture(name)
        for record in report.integrations:
            if record.category == IntegrationCategory.API_INTEGRATION:
                service = (record.service_name or "").lower()
                assert not any(service.startswith(pkg) for pkg in framework_packages), (
                    name,
                    record.service_name,
                )


class _ScriptedGemini:
    """Fake Gemini returning one correct downgrade + three invalid decisions."""

    available = True
    model = "fake"

    def __init__(self, decisions: list[dict]) -> None:
        self._decisions = decisions
        self.calls = 0

    def generate_json(self, prompt: str):
        self.calls += 1
        return {"decisions": self._decisions}

    def generate_text(self, prompt: str):
        return None


def test_ai_classifier_validation_on_benchmark_shape() -> None:
    """AI may downgrade a group; promotion/invention/invalid are rejected."""
    report = scan_fixture("typescript-next")
    findings = report.findings
    groups: dict[str, list] = {}
    for f in findings:
        key = f.integration_key or f"finding:{f.finding_id}"
        groups.setdefault(key, []).append(f)

    framework_key = next(
        k
        for k, fs in groups.items()
        if any(f.integration_category == IntegrationCategory.FRAMEWORK for f in fs)
    )
    api_key = next(
        k
        for k, fs in groups.items()
        if any(f.integration_category == IntegrationCategory.API_INTEGRATION for f in fs)
    )
    gemini = _ScriptedGemini(
        [
            # Promotion attempt: framework -> API. Must be rejected.
            {"integration_key": framework_key, "category": "API_INTEGRATION", "reason": "trying to promote"},
            # Correct downgrade of a confirmed group to review-worthy SDK.
            {"integration_key": api_key, "category": "EXTERNAL_SDK", "reason": "no hostname established"},
            # Invented key: dropped.
            {"integration_key": "provider:imaginary", "category": "FRAMEWORK", "reason": "invented"},
            # Invalid category: dropped.
            {"integration_key": api_key, "category": "NOT_A_CATEGORY", "reason": "bad label"},
        ]
    )
    classifier = FindingClassifier(gemini)
    applied = classifier.apply(findings)
    by_key = {}
    for f in applied:
        by_key.setdefault(f.integration_key or "", f.integration_category)

    assert by_key[framework_key] == IntegrationCategory.FRAMEWORK  # unchanged
    assert by_key[api_key] == IntegrationCategory.EXTERNAL_SDK  # downgrade applied
    assert "provider:imaginary" not in by_key
    assert gemini.calls == 1
