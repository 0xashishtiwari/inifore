"""GitHub App auth tests: config, JWT generation, token exchange (mocked).

No network and no real GitHub credentials are involved: a throwaway
RSA keypair is generated per test and HTTP responses are served by
``httpx.MockTransport``.
"""

import logging
from datetime import UTC, datetime
from pathlib import Path

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app.adapters.github_client import GitHubAPIError, GitHubClient
from app.core.config import Settings
from app.services.github_auth_service import (
    GitHubAppConfigError,
    GitHubAppJWTService,
)

GITHUB_ENV_VARS = [
    "GITHUB_APP_ID",
    "GITHUB_APP_CLIENT_ID",
    "GITHUB_APP_CLIENT_SECRET",
    "GITHUB_APP_SLUG",
    "GITHUB_PRIVATE_KEY_PATH",
    "GITHUB_API_BASE_URL",
]

APP_ID = 12345
CLIENT_SECRET = "test-client-secret-value"


@pytest.fixture(autouse=True)
def _clean_github_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate settings tests from the host environment."""
    for name in GITHUB_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def rsa_keypair(tmp_path: Path) -> tuple[Path, str]:
    """Generate a throwaway RSA keypair; return (private key path, public PEM)."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    key_path = tmp_path / "github-app-private-key.pem"
    key_path.write_bytes(pem)
    public_pem = (
        private_key.public_key()
        .public_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        .decode("utf-8")
    )
    return key_path, public_pem


@pytest.fixture
def github_settings(rsa_keypair: tuple[Path, str]) -> Settings:
    """Fully configured GitHub settings pointing at the throwaway key."""
    key_path, _ = rsa_keypair
    return Settings(
        _env_file=None,
        github_app_id=APP_ID,
        github_app_client_id="Iv23mockclientid",
        github_app_client_secret=CLIENT_SECRET,
        github_app_slug="universal-api-platform",
        github_private_key_path=key_path,
    )


# --- Configuration ---------------------------------------------------------


def test_github_settings_default_to_unset() -> None:
    """Without env vars, GitHub settings are unset (app still runs)."""
    settings = Settings(_env_file=None)
    assert settings.github_app_id is None
    assert settings.github_app_client_id is None
    assert settings.github_app_client_secret is None
    assert settings.github_app_slug is None
    assert settings.github_private_key_path is None
    assert settings.github_api_base_url == "https://api.github.com"
    assert settings.github_app_configured is False


def test_github_settings_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """GITHUB_* environment variables populate the settings (id coerced)."""
    monkeypatch.setenv("GITHUB_APP_ID", "987")
    monkeypatch.setenv("GITHUB_APP_SLUG", "my-app")
    settings = Settings(_env_file=None)
    assert settings.github_app_id == 987
    assert settings.github_app_slug == "my-app"


def test_github_settings_empty_strings_are_unset() -> None:
    """Empty values (as in .env.example) mean 'unset', not empty strings."""
    settings = Settings(
        _env_file=None,
        github_app_id="",
        github_app_client_id="",
        github_app_client_secret="",
        github_app_slug="",
        github_private_key_path="",
    )
    assert settings.github_app_id is None
    assert settings.github_app_client_id is None
    assert settings.github_app_client_secret is None
    assert settings.github_app_slug is None
    assert settings.github_private_key_path is None


def test_github_app_configured_requires_all_values(github_settings: Settings) -> None:
    """github_app_configured is True only with complete configuration."""
    assert github_settings.github_app_configured is True
    incomplete = Settings(
        _env_file=None,
        github_app_id=APP_ID,
        github_private_key_path=github_settings.github_private_key_path,
    )
    assert incomplete.github_app_configured is False


def test_client_secret_is_masked_in_repr(github_settings: Settings) -> None:
    """The client secret never appears in Settings reprs (SecretStr)."""
    assert CLIENT_SECRET not in repr(github_settings)
    secret = github_settings.github_app_client_secret
    assert secret is not None
    assert secret.get_secret_value() == CLIENT_SECRET


# --- JWT generation --------------------------------------------------------


def test_generate_jwt_claims_and_signature(
    github_settings: Settings, rsa_keypair: tuple[Path, str]
) -> None:
    """JWT is RS256-signed by the local key with iss/iat/exp claims."""
    _, public_pem = rsa_keypair
    service = GitHubAppJWTService(github_settings)

    token = service.generate_jwt()

    assert jwt.get_unverified_header(token)["alg"] == "RS256"
    payload = jwt.decode(
        token,
        public_pem,
        algorithms=["RS256"],
        issuer=str(APP_ID),
        options={"require": ["exp", "iat", "iss"]},
    )
    assert payload["iss"] == str(APP_ID)
    assert payload["exp"] - payload["iat"] == 600  # GitHub's 10-minute max
    now = datetime.now(UTC).timestamp()
    assert now - 120 <= payload["iat"] <= now


def test_jwt_value_is_never_logged(
    github_settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """Generating a JWT does not write the token to the logs."""
    service = GitHubAppJWTService(github_settings)
    with caplog.at_level(logging.DEBUG, logger="app.services.github_auth_service"):
        token = service.generate_jwt()
    assert token not in caplog.text


def test_missing_app_id_raises_config_error(
    github_settings: Settings,
) -> None:
    """JWT generation without GITHUB_APP_ID fails with a clear error."""
    settings = Settings(
        _env_file=None,
        github_private_key_path=github_settings.github_private_key_path,
    )
    with pytest.raises(GitHubAppConfigError, match="GITHUB_APP_ID"):
        GitHubAppJWTService(settings)


def test_missing_key_path_raises_config_error() -> None:
    """JWT generation without GITHUB_PRIVATE_KEY_PATH fails clearly."""
    settings = Settings(_env_file=None, github_app_id=APP_ID)
    with pytest.raises(GitHubAppConfigError, match="GITHUB_PRIVATE_KEY_PATH"):
        GitHubAppJWTService(settings)


def test_missing_key_file_raises_config_error(tmp_path: Path) -> None:
    """A configured path that does not exist fails clearly."""
    settings = Settings(
        _env_file=None,
        github_app_id=APP_ID,
        github_private_key_path=tmp_path / "does-not-exist.pem",
    )
    with pytest.raises(GitHubAppConfigError, match="not found"):
        GitHubAppJWTService(settings)


def test_invalid_pem_raises_config_error(tmp_path: Path) -> None:
    """A non-PEM key file fails clearly instead of producing bad JWTs."""
    bad_key = tmp_path / "bad.pem"
    bad_key.write_text("this is not a private key")
    settings = Settings(
        _env_file=None, github_app_id=APP_ID, github_private_key_path=bad_key
    )
    with pytest.raises(GitHubAppConfigError, match="could not be parsed"):
        GitHubAppJWTService(settings)


# --- Installation token exchange (mocked HTTP) ------------------------------


def _mock_client(
    github_settings: Settings,
    *,
    status_code: int,
    payload: dict[str, object],
    captured: dict[str, str],
) -> GitHubClient:
    def handler(request: httpx.Request) -> httpx.Response:
        captured["method"] = request.method
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("Authorization", "")
        captured["accept"] = request.headers.get("Accept", "")
        captured["api_version"] = request.headers.get("X-GitHub-Api-Version", "")
        return httpx.Response(status_code, json=payload)

    return GitHubClient(github_settings, transport=httpx.MockTransport(handler))


def test_create_installation_access_token_success(
    github_settings: Settings, rsa_keypair: tuple[Path, str]
) -> None:
    """Exchange sends a verifiable App JWT and parses the token response."""
    _, public_pem = rsa_keypair
    captured: dict[str, str] = {}
    client = _mock_client(
        github_settings,
        status_code=201,
        payload={
            "token": "ghs_mocktokenvalue",
            "expires_at": "2030-01-01T00:00:00Z",
            "permissions": {"contents": "read", "metadata": "read"},
            "repository_selection": "selected",
        },
        captured=captured,
    )

    result = client.create_installation_access_token(987)

    assert captured["method"] == "POST"
    assert captured["url"].endswith("/app/installations/987/access_tokens")
    assert "application/vnd.github+json" in captured["accept"]
    assert captured["api_version"] == "2022-11-28"
    # The Authorization header carries a genuine App JWT signed by our key.
    app_jwt = captured["authorization"].removeprefix("Bearer ")
    claims = jwt.decode(app_jwt, public_pem, algorithms=["RS256"], issuer=str(APP_ID))
    assert claims["iss"] == str(APP_ID)

    assert result.token == "ghs_mocktokenvalue"
    assert result.expires_at.year == 2030
    assert result.expires_at.tzinfo is not None
    assert result.permissions == {"contents": "read", "metadata": "read"}
    assert result.repository_selection == "selected"
    # Token material must not leak via reprs.
    assert "ghs_mocktokenvalue" not in repr(result)


def test_create_installation_access_token_api_error(
    github_settings: Settings,
) -> None:
    """A non-2xx GitHub response raises GitHubAPIError without secrets."""
    captured: dict[str, str] = {}
    client = _mock_client(
        github_settings,
        status_code=401,
        payload={"message": "Bad credentials"},
        captured=captured,
    )

    with pytest.raises(GitHubAPIError) as exc_info:
        client.create_installation_access_token(987)

    assert exc_info.value.status_code == 401
    assert "Bad credentials" in str(exc_info.value)
    sent_jwt = captured["authorization"].removeprefix("Bearer ")
    assert sent_jwt and sent_jwt not in str(exc_info.value)


def test_create_installation_access_token_rejects_invalid_id(
    github_settings: Settings,
) -> None:
    """A non-positive installation id is rejected before any HTTP call."""
    captured: dict[str, str] = {}
    client = _mock_client(
        github_settings, status_code=201, payload={}, captured=captured
    )
    with pytest.raises(ValueError, match="positive"):
        client.create_installation_access_token(0)
    assert captured == {}


def test_client_requires_github_configuration() -> None:
    """Constructing the client without GitHub config fails fast."""
    with pytest.raises(GitHubAppConfigError):
        GitHubClient(Settings(_env_file=None))
