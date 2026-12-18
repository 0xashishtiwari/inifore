"""Fixture quality metrics (precision/recall/F1 and field accuracy).

Compares normalized findings against labelled expectations.  A
finding matches an expectation when language, integration type, and
(source_file, line_number) agree; URL/method/SDK accuracy are then
measured over the matched pairs.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from app.scanner.models import NormalizedFinding


@dataclass(frozen=True)
class ExpectedFinding:
    language: str
    source_file: str
    line_number: int
    integration_type: str
    url: str | None = None
    url_template: str | None = None
    http_method: str | None = None
    sdk_name: str | None = None
    resolution_status: str | None = None
    detection_method: str | None = None
    api_classification: str | None = None


@dataclass
class LanguageMetrics:
    language: str
    detection_method: str | None = None
    true_positives: int = 0
    false_positives: int = 0
    false_negatives: int = 0
    url_correct: int = 0
    url_total: int = 0
    method_correct: int = 0
    method_total: int = 0
    sdk_correct: int = 0
    sdk_total: int = 0
    classification_correct: int = 0
    classification_total: int = 0
    template_correct: int = 0
    template_total: int = 0
    location_correct: int = 0
    location_total: int = 0

    @property
    def precision(self) -> float:
        denom = self.true_positives + self.false_positives
        return self.true_positives / denom if denom else 1.0

    @property
    def recall(self) -> float:
        denom = self.true_positives + self.false_negatives
        return self.true_positives / denom if denom else 1.0

    @property
    def f1(self) -> float:
        p, r = self.precision, self.recall
        return 2 * p * r / (p + r) if (p + r) else 0.0

    def accuracy(self, correct: int, total: int) -> float:
        return correct / total if total else 1.0

    def summary(self) -> dict[str, float | int | str]:
        return {
            "language": self.language,
            "detection_method": self.detection_method or "",
            "precision": round(self.precision, 4),
            "recall": round(self.recall, 4),
            "f1": round(self.f1, 4),
            "true_positives": self.true_positives,
            "false_positives": self.false_positives,
            "false_negatives": self.false_negatives,
            "url_accuracy": round(self.accuracy(self.url_correct, self.url_total), 4),
            "method_accuracy": round(
                self.accuracy(self.method_correct, self.method_total), 4
            ),
            "sdk_accuracy": round(self.accuracy(self.sdk_correct, self.sdk_total), 4),
            "classification_accuracy": round(
                self.accuracy(self.classification_correct, self.classification_total),
                4,
            ),
            "template_accuracy": round(
                self.accuracy(self.template_correct, self.template_total), 4
            ),
            "location_accuracy": round(
                self.accuracy(self.location_correct, self.location_total), 4
            ),
        }


def _key_from_expected(exp: ExpectedFinding) -> tuple[str, str, str, int]:
    return (
        exp.language.lower(),
        exp.integration_type.lower(),
        exp.source_file.replace("\\", "/"),
        exp.line_number,
    )


def _key_from_finding(f: NormalizedFinding) -> tuple[str, str, str, int]:
    return (
        f.language.lower(),
        f.integration_type.value.lower(),
        f.source_file.replace("\\", "/"),
        f.line_number,
    )


def evaluate(
    findings: list[NormalizedFinding], expected: list[ExpectedFinding]
) -> dict[str, LanguageMetrics]:
    """Score findings per language against labelled expectations."""
    by_language: dict[str, LanguageMetrics] = {}

    def metrics_for(language: str) -> LanguageMetrics:
        return by_language.setdefault(language, LanguageMetrics(language=language))

    expected_by_key: dict[tuple[str, str, str, int], ExpectedFinding] = {}
    for exp in expected:
        expected_by_key.setdefault(_key_from_expected(exp), exp)
        metrics_for(exp.language)

    matched_keys: set[tuple[str, str, str, int]] = set()
    for finding in findings:
        metrics = metrics_for(finding.language)
        key = _key_from_finding(finding)
        exp = expected_by_key.get(key)
        if exp is None or key in matched_keys:
            metrics.false_positives += 1
            continue
        matched_keys.add(key)
        metrics.true_positives += 1
        if exp.url is not None:
            metrics.url_total += 1
            if finding.url == exp.url:
                metrics.url_correct += 1
        if exp.url_template is not None:
            metrics.template_total += 1
            if (
                finding.url_template == exp.url_template
                or finding.url == exp.url_template
            ):
                metrics.template_correct += 1
        if exp.http_method is not None:
            metrics.method_total += 1
            if (finding.http_method or "").upper() == exp.http_method.upper():
                metrics.method_correct += 1
        if exp.sdk_name is not None:
            metrics.sdk_total += 1
            if (
                finding.sdk_name or finding.provider_name or ""
            ).lower() == exp.sdk_name.lower():
                metrics.sdk_correct += 1
        if exp.api_classification is not None:
            metrics.classification_total += 1
            if finding.api_classification.value == exp.api_classification:
                metrics.classification_correct += 1
        metrics.location_total += 1
        if finding.line_number == exp.line_number and finding.source_file.replace(
            "\\", "/"
        ) == exp.source_file.replace("\\", "/"):
            metrics.location_correct += 1

    for key, exp in expected_by_key.items():
        if key not in matched_keys:
            metrics_for(exp.language).false_negatives += 1
    return by_language


def evaluate_by_technique(
    findings: list[NormalizedFinding], expected: list[ExpectedFinding]
) -> dict[tuple[str, str], LanguageMetrics]:
    """Score findings independently by language and detection technique."""
    groups: set[tuple[str, str]] = {
        (finding.language.lower(), finding.detection_method.value)
        for finding in findings
    }
    groups.update(
        (item.language.lower(), item.detection_method)
        for item in expected
        if item.detection_method is not None
    )
    results: dict[tuple[str, str], LanguageMetrics] = {}
    for language, technique in sorted(groups):
        language_findings = [
            finding
            for finding in findings
            if finding.language.lower() == language
            and finding.detection_method.value == technique
        ]
        technique_expected = [
            item
            for item in expected
            if item.language.lower() == language
            and item.detection_method == technique
        ]
        metrics = evaluate(language_findings, technique_expected).get(language)
        if metrics is None:
            metrics = LanguageMetrics(language=language)
        metrics.detection_method = technique
        results[(language, technique)] = metrics
    return results


@dataclass
class FixtureExpectation:
    """Labelled expectations for one fixture file, keyed by language."""

    expected: list[ExpectedFinding] = field(default_factory=list)
