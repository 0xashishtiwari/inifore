"""GitHub installation callback flow tests (mocked GitHub API).

The GitHub client is replaced with an in-memory fake via FastAPI
dependency overrides; no real GitHub credentials or network are used.
"""

import hashlib
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.adapters.github_client import (
    GitHubAPIError,
    GitHubClient,
    GitHubInstallationInfo,
    InstallationAccessToken,
)
from app.api.deps import get_github_client
from app.core.config import Settings, get_settings
from app.main import app
from app.models.github_install_state import GitHubInstallState
from app.models.github_installation import GitHubInstallation

INITIATE_URL = "/api/v1/github/installation/initiate"
CALLBACK_URL = "/api/v1/github/callback"
INSTALLATION_ID = 987654
FAKE_TOKEN_VALUE = "ghs_fake_token_must_not_leak"
PASSWORD = "supersecret-password"


class FakeGitHubClient:
    """In-memory stand-in for GitHubClient recording every call."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, int]] = []
        self.get_error: GitHubAPIError | None = None
        self.token_error: GitHubAPIError | None = None
        self.info = GitHubInstallationInfo(
            installation_id=INSTALLATION_ID,
            account_login="octo-org",
            account_type="Organization",
            account_id=555,
        )
        self.issued_token = InstallationAccessToken(
            token=FAKE_TOKEN_VALUE,
            expires_at=datetime(2030, 1, 1, tzinfo=UTC),
            permissions={"contents": "read"},
        )

    def get_installation(self, installation_id: int) -> GitHubInstallationInfo:
        self.calls.append(("get_installation", installation_id))
        if self.get_error is not None:
            raise self.get_error
        return self.info

    def create_installation_access_token(
        self, installation_id: int
    ) -> InstallationAccessToken:
        self.calls.append(("create_access_token", installation_id))
        if self.token_error is not None:
            raise self.token_error
        return self.issued_token

    def close(self) -> None:
        pass

    def called(self, name: str) -> bool:
        return any(call == name for call, _ in self.calls)


@pytest.fixture(autouse=True)
def _github_slug(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hermetic slug: initiation must not depend on the local .env."""
    monkeypatch.setattr(get_settings(), "github_app_slug", "universal-api-test")


@pytest.fixture
def fake_github() -> FakeGitHubClient:
    """Override the GitHub client dependency with the recording fake."""
    fake = FakeGitHubClient()
    app.dependency_overrides[get_github_client] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_github_client, None)


def _register_user(client: TestClient, email: str) -> tuple[UUID, dict[str, str]]:
    """Register + login; return (user_id, Authorization headers)."""
    registered = client.post(
        "/api/v1/auth/register", json={"email": email, "password": PASSWORD}
    )
    assert registered.status_code == 201
    user_id = UUID(registered.json()["id"])
    login = client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert login.status_code == 200
    headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
    return user_id, headers


def _initiate(client: TestClient, headers: dict[str, str]) -> dict[str, object]:
    response = client.post(INITIATE_URL, headers=headers)
    assert response.status_code == 200
    return response.json()


def _callback(client: TestClient, **params: object):
    return client.get(CALLBACK_URL, params=params)


def _installations(db_session: Session) -> list[GitHubInstallation]:
    return list(db_session.scalars(select(GitHubInstallation)).all())


# --- Initiation -------------------------------------------------------------


def test_initiate_requires_authentication(auth_client: TestClient) -> None:
    """Unauthenticated initiation is rejected with 401."""
    assert auth_client.post(INITIATE_URL).status_code == 401
    bad = {"Authorization": "Bearer not-a-token"}
    assert auth_client.post(INITIATE_URL, headers=bad).status_code == 401


def test_initiate_returns_install_url_and_stores_only_hash(
    auth_client: TestClient, db_session: Session
) -> None:
    """Initiation returns the install URL; DB stores only the state hash."""
    user_id, headers = _register_user(auth_client, "owner@example.com")

    body = _initiate(auth_client, headers)

    state = body["state"]
    assert isinstance(state, str) and len(state) >= 32
    assert body["install_url"] == (
        f"https://github.com/apps/universal-api-test/installations/new?state={state}"
    )
    row = db_session.scalar(select(GitHubInstallState))
    assert row is not None
    assert row.user_id == user_id
    assert row.state_hash == hashlib.sha256(state.encode()).hexdigest()
    assert row.state_hash != state


# --- Callback: happy path and association ------------------------------------


def test_valid_installation_callback(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """Valid state + installation connects and persists for the right user."""
    user_id, headers = _register_user(auth_client, "owner@example.com")
    state = _initiate(auth_client, headers)["state"]

    response = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state=state,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "connected"
    assert body["installation_id"] == INSTALLATION_ID
    assert body["account_login"] == "octo-org"
    assert body["account_type"] == "Organization"
    # The installation token was exchanged but never exposed.
    assert FAKE_TOKEN_VALUE not in response.text
    assert fake_github.called("get_installation")
    assert fake_github.called("create_access_token")

    rows = _installations(db_session)
    assert len(rows) == 1
    assert rows[0].user_id == user_id
    assert rows[0].installation_id == INSTALLATION_ID
    assert rows[0].account_login == "octo-org"
    assert rows[0].account_type == "Organization"
    assert rows[0].created_at is not None and rows[0].updated_at is not None
    # State was consumed.
    assert db_session.scalar(select(GitHubInstallState)) is None


def test_callback_without_setup_action_succeeds(
    auth_client: TestClient, fake_github: FakeGitHubClient
) -> None:
    """GitHub may omit setup_action; the callback still connects."""
    _, headers = _register_user(auth_client, "owner@example.com")
    state = _initiate(auth_client, headers)["state"]
    response = _callback(auth_client, installation_id=INSTALLATION_ID, state=state)
    assert response.status_code == 200


def test_callback_user_comes_from_state_not_url(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """A user_id in the callback URL is ignored; the state owner wins."""
    owner_id, owner_headers = _register_user(auth_client, "owner@example.com")
    other_id, _ = _register_user(auth_client, "other@example.com")
    state = _initiate(auth_client, owner_headers)["state"]

    response = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state=state,
        user_id=str(other_id),  # attacker-controlled, must be ignored
    )

    assert response.status_code == 200
    rows = _installations(db_session)
    assert len(rows) == 1
    assert rows[0].user_id == owner_id


# --- Callback: state validation ----------------------------------------------


def test_callback_invalid_state_rejected(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """An unknown state yields 400 and never reaches the GitHub API."""
    response = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state="totally-bogus-state",
    )
    assert response.status_code == 400
    assert fake_github.calls == []
    assert _installations(db_session) == []


def test_callback_missing_state_rejected(auth_client: TestClient) -> None:
    """A callback without state is rejected with 400."""
    response = _callback(
        auth_client, installation_id=INSTALLATION_ID, setup_action="install"
    )
    assert response.status_code == 400


def test_callback_expired_state_rejected(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """An expired state yields 400, is consumed, and calls no GitHub API."""
    _, headers = _register_user(auth_client, "owner@example.com")
    state = _initiate(auth_client, headers)["state"]

    row = db_session.scalar(select(GitHubInstallState))
    assert row is not None
    row.expires_at = datetime.now(UTC) - timedelta(minutes=1)
    db_session.commit()

    response = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state=state,
    )

    assert response.status_code == 400
    assert fake_github.calls == []
    assert db_session.scalar(select(GitHubInstallState)) is None
    assert _installations(db_session) == []


def test_callback_state_replay_rejected(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """A consumed state cannot be replayed for a second callback."""
    _, headers = _register_user(auth_client, "owner@example.com")
    state = _initiate(auth_client, headers)["state"]

    first = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state=state,
    )
    assert first.status_code == 200

    second = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state=state,
    )
    assert second.status_code == 400
    assert len(_installations(db_session)) == 1


# --- Callback: parameter validation ------------------------------------------


@pytest.mark.parametrize(
    ("params", "expected_status"),
    [
        ({"setup_action": "install"}, 400),  # missing installation_id
        ({"installation_id": 0}, 400),
        ({"installation_id": -5}, 400),
        ({"installation_id": "not-a-number"}, 422),
    ],
)
def test_callback_invalid_installation_id(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    params: dict[str, object],
    expected_status: int,
) -> None:
    """Missing/non-positive installation IDs are rejected before state use."""
    _, headers = _register_user(auth_client, "owner@example.com")
    state = _initiate(auth_client, headers)["state"]

    response = _callback(auth_client, state=state, **params)

    assert response.status_code == expected_status
    assert fake_github.calls == []
    # Parameter validation happens before consumption: state still exists.
    assert db_session.scalar(select(GitHubInstallState)) is not None


def test_callback_invalid_setup_action_rejected(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """An unknown setup_action yields 400 without consuming the state."""
    _, headers = _register_user(auth_client, "owner@example.com")
    state = _initiate(auth_client, headers)["state"]

    response = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="explode",
        state=state,
    )
    assert response.status_code == 400
    assert fake_github.calls == []

    # The state is still usable with a corrected callback.
    retry = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state=state,
    )
    assert retry.status_code == 200


# --- Callback: duplicates and GitHub errors -----------------------------------


def test_duplicate_callback_same_user_is_idempotent(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """A second legitimate callback for the same user creates no duplicate."""
    _, headers = _register_user(auth_client, "owner@example.com")

    first_state = _initiate(auth_client, headers)["state"]
    first = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state=first_state,
    )
    second_state = _initiate(auth_client, headers)["state"]
    second = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="update",
        state=second_state,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["id"] == second.json()["id"]
    count = db_session.scalar(select(func.count()).select_from(GitHubInstallation))
    assert count == 1


def test_installation_owned_by_other_user_conflicts(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """An installation already connected to another user yields 409."""
    owner_id, owner_headers = _register_user(auth_client, "owner@example.com")
    _, other_headers = _register_user(auth_client, "other@example.com")

    owner_state = _initiate(auth_client, owner_headers)["state"]
    assert (
        _callback(
            auth_client,
            installation_id=INSTALLATION_ID,
            setup_action="install",
            state=owner_state,
        ).status_code
        == 200
    )

    other_state = _initiate(auth_client, other_headers)["state"]
    conflict = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state=other_state,
    )

    assert conflict.status_code == 409
    rows = _installations(db_session)
    assert len(rows) == 1
    assert rows[0].user_id == owner_id


def test_github_verification_error_returns_502(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """GitHub 404 on verification yields 502, persists nothing, leaks nothing."""
    fake_github.get_error = GitHubAPIError("Not Found", status_code=404)
    _, headers = _register_user(auth_client, "owner@example.com")
    state = _initiate(auth_client, headers)["state"]

    response = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state=state,
    )

    assert response.status_code == 502
    assert FAKE_TOKEN_VALUE not in response.text
    assert _installations(db_session) == []


def test_github_token_exchange_error_returns_502(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """GitHub 401 on token exchange yields 502 and persists nothing."""
    fake_github.token_error = GitHubAPIError("Bad credentials", status_code=401)
    _, headers = _register_user(auth_client, "owner@example.com")
    state = _initiate(auth_client, headers)["state"]

    response = _callback(
        auth_client,
        installation_id=INSTALLATION_ID,
        setup_action="install",
        state=state,
    )

    assert response.status_code == 502
    assert _installations(db_session) == []


# --- Client: get_installation (mocked transport) ------------------------------


def test_get_installation_client_mocked(tmp_path: Path) -> None:
    """GitHubClient.get_installation parses the installation payload."""
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    key_path = tmp_path / "key.pem"
    key_path.write_bytes(pem)
    settings = Settings(
        _env_file=None, github_app_id=12345, github_private_key_path=key_path
    )

    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("Authorization", "")
        return httpx.Response(
            200,
            json={
                "id": INSTALLATION_ID,
                "account": {
                    "login": "octo-org",
                    "type": "Organization",
                    "id": 555,
                },
                "suspended_at": None,
            },
        )

    client = GitHubClient(settings, transport=httpx.MockTransport(handler))
    info = client.get_installation(INSTALLATION_ID)

    assert captured["url"].endswith(f"/app/installations/{INSTALLATION_ID}")
    assert captured["authorization"].startswith("Bearer ")
    assert info.installation_id == INSTALLATION_ID
    assert info.account_login == "octo-org"
    assert info.account_type == "Organization"
    assert info.account_id == 555
