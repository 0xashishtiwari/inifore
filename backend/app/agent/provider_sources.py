"""Where to watch for API changes, per provider / from evidence.

Monitoring sources come from exactly two places — never invented by
the LLM:

1. A small curated catalog of well-known public docs/changelog URLs
   keyed by the scanner registry's ``provider_id`` (Stripe, OpenAI…).
2. Deterministic OpenAPI candidate URLs derived from the evidence's
   own ``base_url`` origin (``/openapi.json``, ``/swagger.json``,
   ``/openapi.yaml``).  The fetcher tolerates 404s, so a wrong guess
   costs one request, never a false alarm.

LLM-suggested URLs are accepted only when their hostname was already
present in scanner evidence (enforced in the agent).
"""

from __future__ import annotations

from urllib.parse import urlparse

# provider_id -> (docs_url, changelog_url | None)
PROVIDER_SOURCES: dict[str, tuple[str, str | None]] = {
    "openai": (
        "https://platform.openai.com/docs/api-reference",
        "https://platform.openai.com/changelog",
    ),
    "anthropic": (
        "https://docs.anthropic.com/en/api",
        "https://docs.anthropic.com/en/release-notes",
    ),
    "stripe": ("https://docs.stripe.com/api", "https://docs.stripe.com/changelog"),
    "github": ("https://docs.github.com/en/rest", None),
    "gitlab": ("https://docs.gitlab.com/api/", None),
    "twilio": ("https://www.twilio.com/docs/usage/api", None),
    "sendgrid": ("https://docs.sendgrid.com/api-reference", None),
    "slack": ("https://api.slack.com/methods", "https://api.slack.com/changelog"),
    "discord": ("https://discord.com/developers/docs/intro", None),
    "telegram": ("https://core.telegram.org/botapi", None),
    "supabase": ("https://supabase.com/docs/reference/api", None),
    "firebase": ("https://firebase.google.com/docs", None),
    "google_cloud": ("https://cloud.google.com/apis/docs/overview", None),
    "aws": ("https://docs.aws.amazon.com", None),
    "azure": ("https://learn.microsoft.com/en-us/azure/", None),
    "sentry": ("https://docs.sentry.io/product/releases/", None),
    "auth0": ("https://auth0.com/docs/api", None),
    "clerk": ("https://clerk.com/docs", None),
    "paypal": ("https://developer.paypal.com/docs/api/overview/", None),
    "razorpay": ("https://razorpay.com/docs/api/", None),
    "resend": ("https://resend.com/docs/api-reference", None),
    "mailgun": ("https://documentation.mailgun.com/", None),
    "mailchimp": (
        "https://mailchimp.com/developer/marketing/api/",
        None,
    ),
    "shopify": ("https://shopify.dev/docs/api", None),
    "spotify": ("https://developer.spotify.com/documentation/web-api", None),
    "plaid": ("https://plaid.com/docs/api/", None),
    "pusher": ("https://pusher.com/docs/channels/", None),
    "algolia": ("https://www.algolia.com/doc/rest-api/", None),
    "mapbox": ("https://docs.mapbox.com/api/", None),
    "posthog": ("https://posthog.com/docs/api", None),
    "mixpanel": ("https://developer.mixpanel.com/reference", None),
    "segment": ("https://segment.com/docs/connections/specification/", None),
    "openweather": ("https://openweathermap.org/api", None),
    "newsapi": ("https://newsapi.org/docs/endpoints", None),
    "unsplash": ("https://unsplash.com/documentation", None),
}

_OPENAPI_PATHS = ("/openapi.json", "/swagger.json", "/openapi.yaml")


def origin_of(url: str | None) -> str | None:
    """``scheme://host[:port]`` for an absolute http(s) URL, else None."""
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    netloc = parsed.hostname
    if parsed.port:
        netloc = f"{netloc}:{parsed.port}"
    return f"{parsed.scheme}://{netloc}"


def derive_sources(
    *,
    provider_id: str | None,
    base_url: str | None,
    service_name: str | None = None,
) -> list[dict[str, str]]:
    """Deterministic monitoring sources for one integration.

    Returns dicts with ``source_type`` (``openapi``/``docs``/
    ``changelog``), ``source_url``, ``label`` and ``origin="system"``.
    """
    sources: list[dict[str, str]] = []
    seen: set[str] = set()

    def add(source_type: str, url: str, label: str) -> None:
        normalized = url.strip()
        if not normalized or normalized in seen:
            return
        seen.add(normalized)
        sources.append(
            {
                "source_type": source_type,
                "source_url": normalized,
                "label": label,
                "origin": "system",
            }
        )

    if provider_id and provider_id in PROVIDER_SOURCES:
        docs_url, changelog_url = PROVIDER_SOURCES[provider_id]
        add("docs", docs_url, f"{service_name or provider_id} API documentation")
        if changelog_url:
            add("changelog", changelog_url, f"{service_name or provider_id} changelog")

    origin = origin_of(base_url)
    if origin:
        for path in _OPENAPI_PATHS:
            add("openapi", origin + path, f"OpenAPI spec at {origin}{path}")

    return sources
