"""Synchronous Google Gemini client (used from Celery workers).

Only ever called with redacted scanner evidence (the scanner redacts
secrets before persistence).  The API key comes from settings
(``GEMINI_API_KEY``), is sent only in the ``x-goog-api-key`` header to
``generativelanguage.googleapis.com``, and is never logged.  Every
failure mode returns ``None`` so callers fall back to deterministic
rules — the agent must never break a scan or a monitoring check.
"""

from __future__ import annotations

import json
import re
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_ENDPOINT = (
    "https://generativelanguage.googleapis.com/v1beta/models/"
    "{model}:generateContent"
)
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.MULTILINE)


class GeminiClient:
    """Minimal Gemini ``generateContent`` client with JSON mode."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self._settings = settings or get_settings()
        self._transport = transport
        # usageMetadata from the most recent successful response
        # (promptTokenCount/candidatesTokenCount/…), for cost reporting.
        self.last_usage_metadata: dict[str, Any] | None = None
        self.call_count = 0

    @property
    def available(self) -> bool:
        """True when a non-empty API key is configured."""
        key = self._settings.gemini_api_key
        return key is not None and bool(key.get_secret_value().strip())

    @property
    def model(self) -> str:
        return self._settings.gemini_model

    def generate_json(self, prompt: str) -> dict[str, Any] | None:
        """Ask Gemini for a JSON object; ``None`` on any failure."""
        text = self._generate_text(prompt, json_mode=True)
        if text is None:
            return None
        cleaned = _FENCE_RE.sub("", text.strip())
        try:
            parsed = json.loads(cleaned)
        except (json.JSONDecodeError, TypeError):
            # Last resort: first {...} block in the response.
            match = re.search(r"\{.*\}", cleaned, re.DOTALL)
            if match is None:
                return None
            try:
                parsed = json.loads(match.group(0))
            except json.JSONDecodeError:
                return None
        return parsed if isinstance(parsed, dict) else None

    def generate_text(self, prompt: str) -> str | None:
        """Ask Gemini for free text; ``None`` on any failure."""
        return self._generate_text(prompt, json_mode=False)

    def _generate_text(self, prompt: str, *, json_mode: bool) -> str | None:
        if not self.available:
            return None
        assert self._settings.gemini_api_key is not None
        api_key = self._settings.gemini_api_key.get_secret_value()
        generation_config: dict[str, Any] = {
            "temperature": 0.2,
            "maxOutputTokens": 8192,
        }
        if json_mode:
            generation_config["responseMimeType"] = "application/json"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": generation_config,
        }
        try:
            with httpx.Client(
                timeout=self._settings.gemini_timeout_seconds,
                transport=self._transport,
            ) as client:
                response = client.post(
                    _ENDPOINT.format(model=self.model),
                    json=payload,
                    headers={
                        "Content-Type": "application/json",
                        "x-goog-api-key": api_key,
                    },
                )
        except httpx.RequestError as exc:
            logger.warning(
                "Gemini request failed",
                extra={"error": type(exc).__name__},
            )
            return None
        if response.status_code != 200:
            logger.warning(
                "Gemini returned an error status",
                extra={"status_code": response.status_code},
            )
            return None
        self.call_count += 1
        try:
            data = response.json()
            usage = data.get("usageMetadata")
            self.last_usage_metadata = usage if isinstance(usage, dict) else None
            candidates = data.get("candidates") or []
            parts = (candidates[0].get("content") or {}).get("parts") or []
            text = "".join(
                part.get("text", "") for part in parts if isinstance(part, dict)
            ).strip()
        except (ValueError, AttributeError, IndexError, KeyError, TypeError):
            return None
        return text or None
