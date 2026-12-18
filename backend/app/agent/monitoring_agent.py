"""Monitoring agent: scanner records -> APIs worth monitoring.

Input: the scanner's consolidated integration records (already grouped
by service identity, with assets/links/internal routes classified
separately).  Output: one :class:`AgentCandidate` per genuine
third-party API, with a verdict the user approves before anything is
monitored:

- ``MONITOR`` — confirmed external API/SDK usage; recommended.
- ``REVIEW``  — plausible external API but something is unresolved
  (unknown hostname, dynamic base URL…); user decides.
- ``IGNORE``  — LLM judged it not a genuine external API (only ever a
  downgrade of a deterministic REVIEW, never of a confirmed MONITOR).

Deterministic rules always run first and always work.  When
``GEMINI_API_KEY`` is configured, Gemini additionally reviews each
candidate.  Hard constraints enforced in code (the LLM cannot override
them):

- Hostnames/base URLs in the output always come from scanner evidence;
  the model may not invent or change them.
- ``MONITOR`` requires deterministic eligibility ``READY_TO_MONITOR``.
- Suggested source URLs must already appear in the evidence or the
  curated provider catalog.
- Malformed/failed LLM responses degrade to the deterministic verdict.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from app.agent.gemini_client import GeminiClient
from app.agent.provider_sources import derive_sources, origin_of
from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

VERDICT_MONITOR = "MONITOR"
VERDICT_REVIEW = "REVIEW"
VERDICT_IGNORE = "IGNORE"
_VERDICTS = {VERDICT_MONITOR, VERDICT_REVIEW, VERDICT_IGNORE}
_SOURCE_TYPES = {"openapi", "docs", "changelog", "endpoint", "custom"}


@dataclass
class AgentCandidate:
    """One third-party API the agent proposes for monitoring approval."""

    integration_key: str
    service_name: str
    category: str
    verdict: str  # MONITOR | REVIEW | IGNORE
    reasoning: str
    confidence: float
    hostname: str | None = None
    base_url: str | None = None
    provider_id: str | None = None
    eligibility: str = "NOT_MONITORABLE"
    sdk_name: str | None = None
    http_client: str | None = None
    importance: str = "UNKNOWN"
    features: list[str] = field(default_factory=list)
    operations: list[dict[str, Any]] = field(default_factory=list)
    source_files: list[str] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    unresolved_items: list[str] = field(default_factory=list)
    suggested_sources: list[dict[str, str]] = field(default_factory=list)
    model: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "integration_key": self.integration_key,
            "service_name": self.service_name,
            "category": self.category,
            "verdict": self.verdict,
            "reasoning": self.reasoning,
            "confidence": self.confidence,
            "hostname": self.hostname,
            "base_url": self.base_url,
            "provider_id": self.provider_id,
            "eligibility": self.eligibility,
            "sdk_name": self.sdk_name,
            "http_client": self.http_client,
            "importance": self.importance,
            "features": self.features,
            "operations": self.operations,
            "source_files": self.source_files,
            "evidence": self.evidence,
            "unresolved_items": self.unresolved_items,
            "suggested_sources": self.suggested_sources,
            "model": self.model,
        }


@dataclass
class AgentAnalysis:
    """Agent output for one scan: candidates + what was excluded and why."""

    candidates: list[AgentCandidate] = field(default_factory=list)
    excluded_count: int = 0
    excluded_reasons: dict[str, int] = field(default_factory=dict)
    model_used: str | None = None


def _record_dict(record: Any) -> dict[str, Any]:
    """Normalize an IntegrationRecord (pydantic) or plain dict to a dict."""
    if isinstance(record, dict):
        return record
    if hasattr(record, "model_dump"):
        return record.model_dump(mode="json")
    return dict(vars(record))


def _deterministic_verdict(record: dict[str, Any]) -> tuple[str, str] | None:
    """(verdict, reasoning) from evidence alone, or None to exclude."""
    category = str(record.get("category") or "")
    operations = record.get("operations") or []
    eligibility = str(record.get("monitoring_eligibility") or "")
    hostname = record.get("hostname")
    base_url = record.get("base_url")
    service = record.get("service_name") or "Unknown external service"

    if category == "API_INTEGRATION":
        if eligibility == "READY_TO_MONITOR":
            where = hostname or origin_of(base_url) or record.get("provider_id")
            return (
                VERDICT_MONITOR,
                f"Confirmed third-party API usage for {service}"
                + (f" via {where}" if where else "")
                + f" ({len(operations)} operation(s) in source evidence).",
            )
        if eligibility == "NEEDS_CONTRACT_DISCOVERY":
            return (
                VERDICT_REVIEW,
                (
                    f"SDK operation(s) for {service} are invoked in source, "
                    "but no hostname/base URL could be established, so the "
                    "contract to watch is not yet known."
                ),
            )
        return (
            VERDICT_REVIEW,
            (
                f"Outbound usage for {service} is evidenced, but the "
                "destination is unresolved; a human should confirm it is a "
                "third-party API."
            ),
        )
    if category == "UNKNOWN_EXTERNAL":
        if operations:
            return (
                VERDICT_REVIEW,
                (
                    f"Unresolved outbound call(s) attributed to {service}: "
                    "the destination could not be established statically, so "
                    "this needs user review before monitoring."
                ),
            )
        return None
    return None


class MonitoringAgent:
    """Decides which scanner integrations should be monitored."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        gemini_client: GeminiClient | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._gemini = gemini_client or GeminiClient(self._settings)

    @property
    def llm_available(self) -> bool:
        return self._gemini.available

    # -- main entry point ---------------------------------------------------

    def analyze(self, records: list[Any]) -> AgentAnalysis:
        """Classify consolidated integration records into candidates."""
        analysis = AgentAnalysis()
        candidates: list[AgentCandidate] = []

        for raw in records:
            record = _record_dict(raw)
            verdict_reasoning = _deterministic_verdict(record)
            if verdict_reasoning is None:
                category = str(record.get("category") or "UNKNOWN")
                analysis.excluded_count += 1
                analysis.excluded_reasons[category] = (
                    analysis.excluded_reasons.get(category, 0) + 1
                )
                continue
            verdict, reasoning = verdict_reasoning
            candidates.append(
                AgentCandidate(
                    integration_key=str(record.get("integration_key") or ""),
                    service_name=str(record.get("service_name") or "Unknown"),
                    category=str(record.get("category") or ""),
                    verdict=verdict,
                    reasoning=reasoning,
                    confidence=float(record.get("confidence") or 0.5),
                    hostname=record.get("hostname"),
                    base_url=record.get("base_url"),
                    provider_id=record.get("provider_id"),
                    eligibility=str(record.get("monitoring_eligibility") or ""),
                    sdk_name=record.get("sdk_name"),
                    http_client=record.get("http_client"),
                    importance=str(record.get("importance") or "UNKNOWN"),
                    features=list(record.get("application_features") or []),
                    operations=list(record.get("operations") or []),
                    source_files=list(record.get("source_files") or []),
                    evidence=list(record.get("evidence") or [])[:20],
                    unresolved_items=list(record.get("unresolved_items") or []),
                    suggested_sources=derive_sources(
                        provider_id=record.get("provider_id"),
                        base_url=record.get("base_url"),
                        service_name=record.get("service_name"),
                    ),
                )
            )

        if candidates and self._gemini.available:
            self._refine_with_gemini(candidates, analysis)

        # Recommended first, then review; deterministic tie-breaks.
        verdict_rank = {VERDICT_MONITOR: 0, VERDICT_REVIEW: 1, VERDICT_IGNORE: 2}
        candidates.sort(
            key=lambda c: (
                verdict_rank.get(c.verdict, 1),
                -c.confidence,
                c.service_name.lower(),
                c.integration_key,
            )
        )
        analysis.candidates = candidates
        return analysis

    # -- Gemini refinement ----------------------------------------------------

    def _refine_with_gemini(
        self, candidates: list[AgentCandidate], analysis: AgentAnalysis
    ) -> None:
        cap = max(1, self._settings.monitoring_agent_max_candidates)
        batch = candidates[:cap]
        payload = []
        for candidate in batch:
            payload.append(
                {
                    "integration_key": candidate.integration_key,
                    "service_name": candidate.service_name,
                    "category": candidate.category,
                    "hostname": candidate.hostname,
                    "base_url": candidate.base_url,
                    "sdk_name": candidate.sdk_name,
                    "provider_id": candidate.provider_id,
                    "operations": [
                        {
                            "operation": op.get("operation"),
                            "http_method": op.get("http_method"),
                            "endpoint": op.get("endpoint"),
                            "source_file": op.get("source_file"),
                        }
                        for op in candidate.operations[:10]
                    ],
                    "features": candidate.features[:10],
                    "source_files": candidate.source_files[:5],
                    "deterministic_verdict": candidate.verdict,
                    "deterministic_reasoning": candidate.reasoning,
                }
            )
        prompt = (
            "You are reviewing static-analysis evidence from a user's "
            "repository to decide which third-party APIs should be monitored "
            "for changes. For each candidate decide verdict MONITOR (genuine "
            "external API/SDK usage worth monitoring), REVIEW (plausible but "
            "uncertain), or IGNORE (not a genuine external API, e.g. internal "
            "route, asset, link, or unused dependency).\n"
            "Hard rules: you must NOT invent or change hostnames, base URLs, "
            "endpoints, or providers — only use the evidence given. Never "
            "upgrade REVIEW to MONITOR. Base your answer only on the evidence.\n"
            "Return JSON only: {\"decisions\": [{\"integration_key\": \"...\", "
            "\"verdict\": \"MONITOR|REVIEW|IGNORE\", \"confidence\": 0.0-1.0, "
            "\"reasoning\": \"one sentence\"}]}\n\n"
            "Candidates:\n" + json.dumps(payload, ensure_ascii=False)[:12000]
        )
        result = self._gemini.generate_json(prompt)
        if result is None:
            logger.info("Monitoring agent: Gemini unavailable, deterministic only")
            return
        decisions = result.get("decisions")
        if not isinstance(decisions, list):
            return
        by_key = {c.integration_key: c for c in batch}
        seen_keys: set[str] = set()
        for decision in decisions:
            if not isinstance(decision, dict):
                continue
            key = decision.get("integration_key")
            if not isinstance(key, str) or key not in by_key or key in seen_keys:
                continue
            seen_keys.add(key)
            candidate = by_key[key]
            llm_verdict = str(decision.get("verdict") or "").upper()
            if llm_verdict not in _VERDICTS:
                continue
            reasoning = str(decision.get("reasoning") or "").strip()
            try:
                confidence = float(decision.get("confidence"))
                confidence = max(0.0, min(1.0, confidence))
            except (TypeError, ValueError):
                confidence = candidate.confidence

            if candidate.verdict == VERDICT_MONITOR:
                # A confirmed API can be softened to REVIEW, never dropped
                # or reclassified on LLM say-so alone.
                final = VERDICT_REVIEW if llm_verdict == VERDICT_IGNORE else VERDICT_MONITOR
            elif candidate.verdict == VERDICT_REVIEW:
                # REVIEW can go to IGNORE or stay REVIEW, never auto-MONITOR.
                final = VERDICT_IGNORE if llm_verdict == VERDICT_IGNORE else VERDICT_REVIEW
            else:
                final = candidate.verdict

            candidate.verdict = final
            candidate.confidence = confidence
            candidate.model = self._gemini.model
            if reasoning:
                candidate.reasoning = f"{candidate.reasoning} Agent: {reasoning}"
            analysis.model_used = self._gemini.model

    # -- change summarization (used for PR bodies) ----------------------------

    def suggest_migration(self, *, summary: str, operations: list[dict[str, Any]]) -> str | None:
        """Optional LLM migration guidance for a detected API change."""
        if not self._gemini.available:
            return None
        ops = [
            {
                "operation": op.get("operation"),
                "http_method": op.get("http_method"),
                "endpoint": op.get("endpoint"),
                "source_file": op.get("source_file"),
            }
            for op in operations[:15]
        ]
        prompt = (
            "A monitored third-party API used by a codebase has changed. "
            "Based ONLY on the change summary and the affected call sites "
            "below, write a short markdown migration checklist (max ~200 "
            "words): what likely breaks, which call sites to check, and "
            "concrete next steps. Do not invent endpoints, parameters, or "
            "providers that are not mentioned.\n\n"
            f"Change summary:\n{summary[:4000]}\n\nAffected call sites:\n"
            + json.dumps(ops, ensure_ascii=False)[:4000]
        )
        text = self._gemini.generate_text(prompt)
        if text and text.strip():
            return text.strip()[:6000]
        return None

