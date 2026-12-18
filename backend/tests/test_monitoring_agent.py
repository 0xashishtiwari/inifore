"""Monitoring agent tests: deterministic verdicts + Gemini refinement rules."""

from typing import Any

import httpx
import pytest

from app.agent.gemini_client import GeminiClient
from app.agent.monitoring_agent import MonitoringAgent
from app.core.config import Settings


class FakeGemini:
    available = True
    model = "fake-model"

    def __init__(self, decisions: list[dict[str, Any]]) -> None:
        self._decisions = decisions
        self.prompts: list[str] = []

    def generate_json(self, prompt: str) -> dict[str, Any] | None:
        self.prompts.append(prompt)
        return {"decisions": self._decisions}

    def generate_text(self, prompt: str) -> str | None:
        return "steps"


class UnavailableGemini:
    available = False
    model = "fake-model"

    def generate_json(self, prompt: str) -> dict[str, Any] | None:
        return None

    def generate_text(self, prompt: str) -> str | None:
        return None


def _settings() -> Settings:
    return Settings(_env_file=None, gemini_api_key=None)


def _record(**overrides: Any) -> dict[str, Any]:
    record: dict[str, Any] = {
        "integration_key": "sdk:stripe",
        "service_name": "Stripe",
        "category": "API_INTEGRATION",
        "hostname": "api.stripe.com",
        "base_url": "https://api.stripe.com",
        "provider_id": "stripe",
        "monitoring_eligibility": "READY_TO_MONITOR",
        "sdk_name": "Stripe",
        "http_client": None,
        "importance": "HIGH",
        "confidence": 0.9,
        "application_features": ["payments"],
        "operations": [
            {
                "finding_id": "f1",
                "integration_type": "sdk",
                "operation": "charges.create",
                "http_method": None,
                "endpoint": None,
                "source_file": "src/pay.py",
                "line_number": 12,
                "confidence": 0.9,
                "evidence": {},
            }
        ],
        "source_files": ["src/pay.py"],
        "evidence": [{"source_file": "src/pay.py", "line_number": 12}],
        "unresolved_items": [],
    }
    record.update(overrides)
    return record


def test_deterministic_verdicts_and_exclusions() -> None:
    agent = MonitoringAgent(_settings())
    result = agent.analyze(
        [
            _record(),
            _record(
                integration_key="sdk:acme-unknown-sdk",
                service_name="acme-unknown-sdk",
                hostname=None,
                base_url=None,
                provider_id=None,
                monitoring_eligibility="NEEDS_CONTRACT_DISCOVERY",
                sdk_name="acme-unknown-sdk",
            ),
            _record(
                integration_key="asset:cdn.example.net",
                service_name="External asset provider",
                category="EXTERNAL_ASSET",
                monitoring_eligibility="NOT_MONITORABLE",
                hostname="cdn.example.net",
            ),
            _record(
                integration_key="finding:xyz",
                service_name="Unknown external service",
                category="UNKNOWN_EXTERNAL",
                monitoring_eligibility="NEEDS_USER_REVIEW",
                hostname=None,
                base_url=None,
                provider_id=None,
            ),
        ]
    )

    by_key = {c.integration_key: c for c in result.candidates}
    assert by_key["sdk:stripe"].verdict == "MONITOR"
    assert by_key["sdk:acme-unknown-sdk"].verdict == "REVIEW"
    assert by_key["finding:xyz"].verdict == "REVIEW"
    assert "asset:cdn.example.net" not in by_key
    assert result.excluded_count == 1
    assert result.excluded_reasons == {"EXTERNAL_ASSET": 1}
    assert result.model_used is None
    # Recommended first.
    assert result.candidates[0].integration_key == "sdk:stripe"


def test_provider_and_openapi_sources_are_derived() -> None:
    agent = MonitoringAgent(_settings())
    result = agent.analyze([_record()])
    urls = {s["source_url"] for s in result.candidates[0].suggested_sources}
    assert "https://docs.stripe.com/api" in urls
    assert "https://api.stripe.com/openapi.json" in urls
    assert "https://api.stripe.com/swagger.json" in urls


def test_gemini_cannot_upgrade_or_drop_confirmed_candidates() -> None:
    gemini = FakeGemini(
        [
            {
                "integration_key": "sdk:stripe",
                "verdict": "IGNORE",
                "confidence": 0.4,
                "reasoning": "looks internal",
            },
            {
                "integration_key": "sdk:acme-unknown-sdk",
                "verdict": "MONITOR",
                "confidence": 9.5,
                "reasoning": "definitely an API",
            },
            {
                "integration_key": "sdk:invented-by-llm",
                "verdict": "MONITOR",
                "confidence": 1.0,
                "reasoning": "hallucinated",
            },
        ]
    )
    agent = MonitoringAgent(_settings(), gemini_client=gemini)  # type: ignore[arg-type]
    result = agent.analyze(
        [
            _record(),
            _record(
                integration_key="sdk:acme-unknown-sdk",
                service_name="acme-unknown-sdk",
                hostname=None,
                base_url=None,
                provider_id=None,
                monitoring_eligibility="NEEDS_CONTRACT_DISCOVERY",
            ),
        ]
    )

    by_key = {c.integration_key: c for c in result.candidates}
    assert by_key["sdk:stripe"].verdict == "REVIEW"  # softened, never dropped
    assert by_key["sdk:acme-unknown-sdk"].verdict == "REVIEW"  # never auto-upgraded
    assert by_key["sdk:acme-unknown-sdk"].confidence == 1.0  # clamped
    assert "sdk:invented-by-llm" not in by_key
    assert result.model_used == "fake-model"
    assert gemini.prompts  # prompt contained the evidence


def test_gemini_failure_falls_back_to_deterministic() -> None:
    class BrokenGemini(FakeGemini):
        def generate_json(self, prompt: str) -> dict[str, Any] | None:
            return None

    agent = MonitoringAgent(
        _settings(), gemini_client=BrokenGemini([])  # type: ignore[arg-type]
    )
    result = agent.analyze([_record()])
    assert result.candidates[0].verdict == "MONITOR"
    assert result.model_used is None


def test_gemini_client_json_mode_and_key_handling(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["key"] = request.headers.get("x-goog-api-key", "")
        captured["url"] = str(request.url)
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [{"text": '{"decisions": []}'}],
                        }
                    }
                ]
            },
        )

    settings = Settings(_env_file=None, gemini_api_key="test-key-123")
    client = GeminiClient(settings, transport=httpx.MockTransport(handler))
    assert client.available is True
    assert client.generate_json("hello") == {"decisions": []}
    assert captured["key"] == "test-key-123"
    assert "gemini-3.5-flash-lite" in captured["url"]

    no_key = GeminiClient(Settings(_env_file=None, gemini_api_key=None))
    assert no_key.available is False
    assert no_key.generate_json("hello") is None


def test_migration_suggestion_requires_llm() -> None:
    agent = MonitoringAgent(_settings(), gemini_client=UnavailableGemini())  # type: ignore[arg-type]
    assert agent.suggest_migration(summary="x", operations=[]) is None
    agent2 = MonitoringAgent(_settings(), gemini_client=FakeGemini([]))  # type: ignore[arg-type]
    assert agent2.suggest_migration(summary="x", operations=[]) == "steps"
