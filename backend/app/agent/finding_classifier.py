"""AI classification of scanner findings/groups, integrated in-pipeline.

The deterministic pipeline (adapters -> classification -> enrichment)
always runs first.  When enabled (`SCANNER_AI_CLASSIFICATION_ENABLED`
with a Gemini key), this classifier reviews each *group* of related
findings (one integration key) with the evidence the scanner actually
extracted and may reclassify the group.

Validation is strict — the model can only ever *downgrade*:

- decisions for integration keys that were not in the prompt are dropped;
- unknown categories are dropped;
- promotion to ``API_INTEGRATION`` is rejected unless the deterministic
  pipeline already classified the group as an API integration;
- hostnames, URLs, endpoints, and operations are never taken from the
  model — only its category + one-sentence reason are accepted, and
  the reason is appended to the persisted classification reason.

Any failure (no key, timeout, malformed JSON) returns the deterministic
result unchanged.
"""

from __future__ import annotations

import json
from typing import Any

from app.core.logging import get_logger
from app.scanner.models import (
    ImportanceLevel,
    IntegrationCategory,
    NormalizedFinding,
)

logger = get_logger(__name__)

_ALLOWED = {category.value for category in IntegrationCategory}


class FindingClassifier:
    """Gemini-backed group classifier with deterministic fallback."""

    def __init__(self, gemini_client: Any) -> None:
        self._gemini = gemini_client

    @property
    def available(self) -> bool:
        return bool(getattr(self._gemini, "available", False))

    def classify_groups(
        self, groups: dict[str, list[NormalizedFinding]]
    ) -> dict[str, tuple[IntegrationCategory, str]]:
        """Validated ``{integration_key: (category, reason)}`` decisions."""
        if not self.available or not groups:
            return {}
        payload: list[dict[str, Any]] = []
        deterministic: dict[str, str] = {}
        for key, findings in groups.items():
            category = (
                findings[0].integration_category.value
                if findings and findings[0].integration_category
                else "UNKNOWN_EXTERNAL"
            )
            deterministic[key] = category
            payload.append(
                {
                    "integration_key": key,
                    "deterministic_category": category,
                    "sdk_package": findings[0].sdk_package if findings else None,
                    "sdk_name": findings[0].sdk_name if findings else None,
                    "provider_name": findings[0].provider_name if findings else None,
                    "hostnames": sorted(
                        {f.hostname for f in findings if f.hostname}
                    )[:3],
                    "operations": sorted(
                        {
                            str(f.evidence.get("operation"))
                            for f in findings
                            if f.evidence.get("operation")
                        }
                    )[:8],
                    "urls": sorted(
                        {f.url or f.url_template for f in findings if f.url or f.url_template}
                    )[:5],
                    "http_methods": sorted(
                        {f.http_method for f in findings if f.http_method}
                    )[:5],
                    "source_files": sorted({f.source_file for f in findings})[:5],
                    "evidence_patterns": [
                        str(f.evidence.get("pattern") or f.original_expression or "")[:160]
                        for f in findings[:3]
                    ],
                }
            )
        prompt = (
            "You are auditing static-analysis findings from a repository "
            "scanner. Each item is a group of related evidence that the "
            "deterministic scanner grouped under one integration_key. "
            "Decide the single correct category for each group using ONLY "
            "the evidence shown (package names, operations, URLs, file "
            "paths, code patterns). Categories: API_INTEGRATION (genuine "
            "external API/SDK actually invoked), EXTERNAL_SDK (SDK "
            "imported/initialized or declared but no operation observed), "
            "FRAMEWORK (web/framework infrastructure such as Next.js, "
            "React, Django routing/navigation/cookie helpers), "
            "UTILITY_LIBRARY (generic helper libraries), INTERNAL_API "
            "(the app's own backend routes), EXTERNAL_ASSET (images, "
            "fonts, media files), EXTERNAL_LINK (navigation/social/"
            "invite links), CONFIGURATION_OR_DOCUMENTATION (schema/docs/"
            "config references), UNKNOWN_EXTERNAL (cannot tell).\n"
            "Rules: never invent services, hostnames, URLs, or operations. "
            "Only return keys present in the input. Prefer the "
            "deterministic category unless the evidence clearly contradicts "
            "it.\n"
            "Return JSON only: {\"decisions\": [{\"integration_key\": \"...\", "
            "\"category\": \"...\", \"reason\": \"one sentence\"}]}\n\n"
            "Groups:\n" + json.dumps(payload, ensure_ascii=False)[:16000]
        )
        result = self._gemini.generate_json(prompt)
        if not isinstance(result, dict):
            return {}
        decisions = result.get("decisions")
        if not isinstance(decisions, list):
            return {}

        validated: dict[str, tuple[IntegrationCategory, str]] = {}
        for decision in decisions:
            if not isinstance(decision, dict):
                continue
            key = decision.get("integration_key")
            if not isinstance(key, str) or key not in groups or key in validated:
                continue
            category_name = str(decision.get("category") or "").upper()
            if category_name not in _ALLOWED:
                continue
            # No promotion: AI may confirm or downgrade, never create a
            # confirmed API integration the deterministic rules rejected.
            if (
                category_name == IntegrationCategory.API_INTEGRATION.value
                and deterministic.get(key) != IntegrationCategory.API_INTEGRATION.value
            ):
                continue
            reason = str(decision.get("reason") or "").strip()[:300]
            validated[key] = (IntegrationCategory(category_name), reason)
        if validated:
            logger.info(
                "AI finding classification applied",
                extra={"groups_reclassified": len(validated)},
            )
        return validated

    def apply(self, findings: list[NormalizedFinding]) -> list[NormalizedFinding]:
        """Return findings with validated AI reclassifications applied."""
        groups: dict[str, list[NormalizedFinding]] = {}
        for finding in findings:
            key = finding.integration_key or f"finding:{finding.finding_id}"
            groups.setdefault(key, []).append(finding)
        decisions = self.classify_groups(groups)
        if not decisions:
            return findings
        updated: list[NormalizedFinding] = []
        for finding in findings:
            key = finding.integration_key or f"finding:{finding.finding_id}"
            decision = decisions.get(key)
            if decision is None:
                updated.append(finding)
                continue
            category, reason = decision
            if finding.integration_category == category:
                updated.append(finding)
                continue
            was_api = (
                finding.integration_category == IntegrationCategory.API_INTEGRATION
            )
            note = f"AI classification: {reason}" if reason else "AI classification"
            base_reason = finding.classification_reason or ""
            combined = f"{base_reason} | {note}".strip(" |")[:600]
            updated.append(
                finding.model_copy(
                    update={
                        "integration_category": category,
                        "classification_reason": combined,
                        # Downgraded groups lose API-only annotations.
                        "application_features": []
                        if was_api and category != IntegrationCategory.API_INTEGRATION
                        else finding.application_features,
                        "importance": ImportanceLevel.UNKNOWN
                        if was_api and category != IntegrationCategory.API_INTEGRATION
                        else finding.importance,
                    }
                )
            )
        return updated
