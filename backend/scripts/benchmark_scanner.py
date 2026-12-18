"""Run the scanner benchmark over labeled fixture repositories.

Usage (from backend/):
    uv run python scripts/benchmark_scanner.py            # deterministic
    uv run python scripts/benchmark_scanner.py --ai       # + real Gemini AI classification

Prints one JSON object: per-fixture precision/recall/grouping/eligibility
and (with --ai) downgrade counts, latency, and token usage per fixture.
Expectations live in tests/fixtures/benchmark/expectations.json.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.agent.finding_classifier import FindingClassifier
from app.agent.gemini_client import GeminiClient
from app.core.config import get_settings
from tests.benchmark_harness import evaluate, load_expectations, scan_fixture


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ai", action="store_true", help="also run real Gemini AI classification")
    args = parser.parse_args()

    expectations = load_expectations()
    settings = get_settings()
    gemini = GeminiClient(settings)
    classifier = FindingClassifier(gemini) if args.ai and gemini.available else None

    fixtures: dict[str, dict] = {}
    totals = {"tp": 0, "fp": 0, "fn": 0, "expected": 0, "predicted": 0}
    ai_totals = {"calls": 0, "prompt_tokens": 0, "output_tokens": 0, "latency_ms": 0.0, "downgrades": 0}

    for name, expected in expectations.items():
        started = time.perf_counter()
        report = scan_fixture(name)
        deterministic_ms = (time.perf_counter() - started) * 1000
        metrics = evaluate(report, expected)
        metrics["scan_ms"] = round(deterministic_ms, 1)
        metrics["languages"] = report.languages

        if classifier is not None:
            groups_before = {
                f.integration_key: (f.integration_category.value if f.integration_category else None)
                for f in report.findings
            }
            ai_started = time.perf_counter()
            calls_before = gemini.call_count
            enriched = classifier.apply(report.findings)
            ai_ms = (time.perf_counter() - started) * 0 + (time.perf_counter() - ai_started) * 1000
            usage = gemini.last_usage_metadata or {}
            downgrades = sum(
                1
                for f in enriched
                if f.integration_key in groups_before
                and f.integration_category is not None
                and groups_before[f.integration_key] != f.integration_category.value
            )
            metrics["ai"] = {
                "latency_ms": round(ai_ms, 1),
                "calls": gemini.call_count - calls_before,
                "prompt_tokens": usage.get("promptTokenCount"),
                "output_tokens": usage.get("candidatesTokenCount"),
                "downgraded_findings": downgrades,
            }
            ai_totals["calls"] += metrics["ai"]["calls"]
            ai_totals["prompt_tokens"] += metrics["ai"]["prompt_tokens"] or 0
            ai_totals["output_tokens"] += metrics["ai"]["output_tokens"] or 0
            ai_totals["latency_ms"] += ai_ms
            ai_totals["downgrades"] += downgrades
            # Re-evaluate with AI-applied findings (records rebuilt).
            from app.scanner.integration_intelligence import build_integration_records

            ai_report = report.model_copy(update={"findings": enriched, "integrations": build_integration_records(enriched)})
            metrics["ai_evaluation"] = evaluate(ai_report, expected)

        fixtures[name] = metrics
        totals["tp"] += metrics["tp"]
        totals["fp"] += metrics["fp"]
        totals["fn"] += metrics["fn"]
        totals["expected"] += metrics["expected_confirmed"]
        totals["predicted"] += metrics["confirmed_records"]

    precision = totals["tp"] / totals["predicted"] if totals["predicted"] else 1.0
    recall = totals["tp"] / totals["expected"] if totals["expected"] else 1.0
    import json

    print(
        json.dumps(
            {
                "ai_enabled": classifier is not None,
                "ai_model": gemini.model if classifier else None,
                "totals": {
                    **totals,
                    "precision": round(precision, 4),
                    "recall": round(recall, 4),
                },
                "ai_totals": ai_totals if classifier else None,
                "fixtures": fixtures,
            },
            indent=2,
            default=str,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
