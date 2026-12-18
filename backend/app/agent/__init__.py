"""Monitoring agent: turns scanner output into monitoring decisions.

Pipeline: scanner findings -> consolidated integration records
(``app.scanner.integration_intelligence``) -> this agent filters them
to genuine third-party APIs, optionally asks Gemini to confirm the
verdict, and proposes sources (OpenAPI specs, docs, changelogs) to
watch for changes.
"""

from app.agent.gemini_client import GeminiClient
from app.agent.monitoring_agent import AgentCandidate, MonitoringAgent

__all__ = ["AgentCandidate", "GeminiClient", "MonitoringAgent"]
