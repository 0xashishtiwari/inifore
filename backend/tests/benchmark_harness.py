"""Shared benchmark harness for scanner validation fixtures.

Labeled expectations live in ``tests/fixtures/benchmark/expectations.json``.
Matching is integration-level: an expected confirmed integration matches a
predicted ``API_INTEGRATION`` record when the registry ``provider_id``
equals the expected one (when given) or the record hostname equals the
expected hostname.  Precision/recall are computed from those matches —
nothing is hardcoded from observed output.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from app.scanner import RepositoryScanner
from app.scanner.models import IntegrationCategory, ScanReport

FIXTURES_ROOT = Path(__file__).resolve().parent / "fixtures" / "benchmark"


def load_expectations() -> dict[str, dict[str, Any]]:
    data = json.loads((FIXTURES_ROOT / "expectations.json").read_text(encoding="utf-8"))
    return data["fixtures"]


def scan_fixture(name: str, *, ai_classifier: Any | None = None) -> ScanReport:
    """Run the real scanner over one benchmark fixture repository."""
    return RepositoryScanner(ai_classifier=ai_classifier).scan(FIXTURES_ROOT / name)


def _matches(record: Any, expected: dict[str, Any]) -> bool:
    provider = record.provider_id if hasattr(record, "provider_id") else record.get("provider_id")
    hostname = record.hostname if hasattr(record, "hostname") else record.get("hostname")
    if expected.get("provider_id") and provider == expected["provider_id"]:
        return True
    return bool(expected.get("hostname") and hostname == expected["hostname"])


def evaluate(report: ScanReport, expected: dict[str, Any]) -> dict[str, Any]:
    """Precision/recall/grouping/eligibility metrics for one fixture scan."""
    confirmed = [
        r for r in report.integrations if r.category == IntegrationCategory.API_INTEGRATION
    ]
    expected_list = expected.get("expected_confirmed") or []
    matched_records: set[int] = set()
    tp = 0
    eligibility_ok = 0
    eligibility_checked = 0
    for exp in expected_list:
        hit = next(
            (i for i, r in enumerate(confirmed) if _matches(r, exp) and i not in matched_records),
            None,
        )
        if hit is not None:
            tp += 1
            matched_records.add(hit)
            if exp.get("eligibility"):
                eligibility_checked += 1
                if confirmed[hit].monitoring_eligibility == exp["eligibility"]:
                    eligibility_ok += 1
    fp_records = [r for i, r in enumerate(confirmed) if i not in matched_records]
    fn = len(expected_list) - tp
    precision = tp / len(confirmed) if confirmed else (1.0 if not expected_list else 0.0)
    recall = tp / len(expected_list) if expected_list else 1.0

    # Detected-but-not-confirmed identities (e.g. EXTERNAL_SDK records).
    detected_not_confirmed = []
    for exp in expected.get("expected_detected_not_confirmed") or []:
        found = any(
            r.category != IntegrationCategory.API_INTEGRATION and _matches(r, exp)
            for r in report.integrations
        )
        detected_not_confirmed.append({**exp, "detected": found})

    categories_present = sorted({r.category.value for r in report.integrations})
    # Eligibility invariant: READY requires an established host.
    ready_without_host = [
        r.integration_key
        for r in report.integrations
        if r.monitoring_eligibility == "READY_TO_MONITOR"
        and not r.hostname
        and not r.base_url
    ]
    return {
        "confirmed_records": len(confirmed),
        "expected_confirmed": len(expected_list),
        "tp": tp,
        "fp": len(fp_records),
        "fn": fn,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "false_positives": [
            {
                "service_name": r.service_name,
                "provider_id": r.provider_id,
                "hostname": r.hostname,
                "integration_key": r.integration_key,
            }
            for r in fp_records
        ],
        "eligibility_correct": eligibility_ok,
        "eligibility_checked": eligibility_checked,
        "ready_without_host": ready_without_host,
        "detected_not_confirmed": detected_not_confirmed,
        "categories_present": categories_present,
        "unknown_present": any(
            f.integration_category == IntegrationCategory.UNKNOWN_EXTERNAL
            for f in report.findings
        ),
        "findings": len(report.findings),
        "records": len(report.integrations),
    }
