"""GitHub App JWT generation from the locally configured private key.

GitHub Apps authenticate as themselves by signing a short-lived JWT
(RS256) with the App private key. This service loads that key from the
local file named by ``GITHUB_PRIVATE_KEY_PATH`` — key material never
comes from the client, is never logged, and only lives in memory in
this service instance.
"""

from datetime import UTC, datetime, timedelta

import jwt
from cryptography.exceptions import UnsupportedAlgorithm
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.core.config import Settings, get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

# GitHub allows at most a 10-minute window between iat and exp; backdate
# iat by 60s to tolerate clock skew between this host and GitHub.
_IAT_BACKDATE_SECONDS = 60
_TOKEN_LIFETIME = timedelta(minutes=10)


class GitHubAppConfigError(Exception):
    """Raised when required GitHub App configuration is missing/invalid."""


class GitHubAppJWTService:
    """Generates signed GitHub App JWTs (RS256) from the configured key."""

    def __init__(self, settings: Settings | None = None) -> None:
        self._settings = settings or get_settings()
        self._validate_required_settings()
        self._private_key_pem = self._load_private_key()

    def _validate_required_settings(self) -> None:
        """Fail fast with an actionable message if JWT config is missing."""
        missing: list[str] = []
        if self._settings.github_app_id is None:
            missing.append("GITHUB_APP_ID")
        if not self._settings.github_private_key_path:
            missing.append("GITHUB_PRIVATE_KEY_PATH")
        if missing:
            raise GitHubAppConfigError(
                "GitHub App configuration incomplete; missing environment "
                f"variable(s): {', '.join(missing)} "
                "(see .env.example)"
            )

    def _load_private_key(self) -> bytes:
        """Read and parse the RSA private key PEM from the configured path."""
        path = self._settings.github_private_key_path
        assert path is not None  # guaranteed by _validate_required_settings
        if not path.is_file():
            raise GitHubAppConfigError(
                "GitHub App private key file not found "
                f"(GITHUB_PRIVATE_KEY_PATH): {path}"
            )
        pem_bytes = path.read_bytes()
        try:
            key = serialization.load_pem_private_key(pem_bytes, password=None)
        except (ValueError, UnsupportedAlgorithm) as exc:
            raise GitHubAppConfigError(
                "GitHub App private key could not be parsed as an "
                f"unencrypted PEM key (GITHUB_PRIVATE_KEY_PATH): {path}"
            ) from exc
        if not isinstance(key, rsa.RSAPrivateKey):
            raise GitHubAppConfigError(
                "GitHub App private key must be an RSA key "
                f"(GITHUB_PRIVATE_KEY_PATH): {path}"
            )
        return pem_bytes

    def generate_jwt(self, *, now: datetime | None = None) -> str:
        """Return a signed App JWT valid for ~10 minutes (GitHub maximum)."""
        issued_at = (now or datetime.now(UTC)) - timedelta(
            seconds=_IAT_BACKDATE_SECONDS
        )
        payload = {
            "iss": str(self._settings.github_app_id),
            "iat": issued_at,
            "exp": issued_at + _TOKEN_LIFETIME,
        }
        token = jwt.encode(payload, self._private_key_pem, algorithm="RS256")
        logger.debug("Generated GitHub App JWT")  # never log the token itself
        return token
