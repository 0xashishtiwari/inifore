"""Secret redaction helpers.

Scanner evidence quotes short source snippets; those snippets must
never carry credential material into logs, the database, or API
responses.  Variable *names* are kept (they are the useful metadata);
only values that look secret are replaced.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

_SECRET_KEY_HINTS = (
    "password",
    "passwd",
    "secret",
    "token",
    "api_key",
    "apikey",
    "api-key",
    "private_key",
    "privatekey",
    "credential",
    "authorization",
    "auth_key",
    "access_key",
    "client_secret",
    "signature",
    "sig",
)

# key = value / key: value / "key": "value"  (value redacted when key is secret-like)
_KV_RE = re.compile(
    r"(?P<key>[\"']?[A-Za-z0-9_\-.]*?(?:password|passwd|secret|token|api[_-]?key|"
    r"private[_-]?key|credential|authorization|access[_-]?key)[A-Za-z0-9_\-.]*?[\"']?"
    r"\s*[:=]\s*)(?P<quote>[\"']?)(?P<value>[^\s\"',;}]+)(?P=quote)",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_BASIC_RE = re.compile(r"(Basic\s+)[A-Za-z0-9+/=]+", re.IGNORECASE)
_PRIVATE_KEY_RE = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)
# Well-known credential token shapes (Stripe/AWS/GitHub/Google/JWT/...).
_TOKEN_SHAPE_RE = re.compile(
    r"(?:sk|pk|rk)_(?:live|test)_[A-Za-z0-9_\-]{8,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AIza[0-9A-Za-z_\-]{20,}"
    r"|xox[baprs]-[A-Za-z0-9\-]{10,}"
    r"|eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}"
)


def is_secret_key(name: str | None) -> bool:
    """True when a configuration/variable name looks credential-bearing."""
    if not name:
        return False
    lowered = name.lower()
    return any(hint in lowered for hint in _SECRET_KEY_HINTS)


def redact_url(url: str | None) -> str | None:
    """Strip URL credentials and redact secret-looking query parameters."""
    if not url:
        return url
    try:
        parsed = urlparse(url)
    except ValueError:
        return url
    netloc = parsed.netloc
    if parsed.username or parsed.password:
        netloc = parsed.hostname or ""
        if parsed.port:
            netloc = f"{netloc}:{parsed.port}"
    query = urlencode(
        [
            (key, "[REDACTED]" if is_secret_key(key) else value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        ]
    )
    if netloc == parsed.netloc and query == parsed.query:
        return url
    return urlunparse(parsed._replace(netloc=netloc, query=query))


def redact_text(text: str | None, *, max_length: int = 500) -> str | None:
    """Redact secret-looking values in a text fragment, then truncate."""
    if text is None:
        return None
    redacted = _PRIVATE_KEY_RE.sub("[REDACTED]", text)
    redacted = _TOKEN_SHAPE_RE.sub("[REDACTED]", redacted)
    redacted = _BEARER_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _BASIC_RE.sub(r"\1[REDACTED]", redacted)
    redacted = _KV_RE.sub(
        lambda m: f"{m.group('key')}{m.group('quote')}[REDACTED]{m.group('quote')}",
        redacted,
    )
    # URLs with embedded credentials anywhere in the fragment.
    redacted = re.sub(
        r"https?://[^\s\"'<>]+",
        lambda m: redact_url(m.group(0)) or m.group(0),
        redacted,
    )
    collapsed = " ".join(redacted.split())
    if len(collapsed) > max_length:
        collapsed = collapsed[:max_length].rstrip() + "…"
    return collapsed


def redact_evidence(evidence: dict) -> dict:
    """Return a copy of an evidence mapping with string values redacted."""
    cleaned: dict = {}
    for key, value in evidence.items():
        if is_secret_key(str(key)) and isinstance(value, str):
            cleaned[key] = "[REDACTED]"
        elif isinstance(value, str):
            cleaned[key] = redact_text(value) or ""
        elif isinstance(value, dict):
            cleaned[key] = redact_evidence(value)
        elif isinstance(value, list):
            cleaned[key] = [
                redact_text(item) if isinstance(item, str) else item for item in value
            ]
        else:
            cleaned[key] = value
    return cleaned
