"""Legacy shim — the LLM monitoring agent now lives in ``app.agent``.

The scanner itself is deterministic (see
``app.scanner.integration_intelligence``).  Semantic review of scanner
output — deciding which third-party APIs should be monitored — is a
downstream service concern implemented by
:class:`app.agent.monitoring_agent.MonitoringAgent`, which optionally
consults Google Gemini and always falls back to deterministic rules.
This module re-exports that agent so older import paths keep working.
"""

from app.agent.monitoring_agent import MonitoringAgent

__all__ = ["MonitoringAgent"]
