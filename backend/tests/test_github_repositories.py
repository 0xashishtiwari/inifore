"""GitHub repository listing + synchronization tests (mocked GitHub API)."""

from datetime import UTC, datetime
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
    GitHubRateLimitError,
    GitHubRepositoryInfo,
    GitHubRepositoryPage,
    InstallationAccessToken,
)
from app.api.deps import get_github_client
from app.core.config import Settings
from app.main import app
from app.models.github_installation import GitHubInstallation
from app.models.repository import Repository

REPOSITORIES_URL = "/api/v1/github/repositories"
PASSWORD = "supersecret-password"
FAKE_TOKEN_VALUE = "ghs_fake_token_must_not_leak"


def make_info(
    repo_id: int,
    name: str,
    *,
    description: str | None = "A test repository",
    is_private: bool = False,
    default_branch: str | None = "main",
    owner: str = "octo-org",
) -> GitHubRepositoryInfo:
    return GitHubRepositoryInfo(
        github_repo_id=repo_id,
        name=name,
        full_name=f"{owner}/{name}",
        description=description,
        is_private=is_private,
        default_branch=default_branch,
        html_url=f"https://github.com/{owner}/{name}",
        owner_login=owner,
        updated_at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC),
    )


class FakeGitHubClient:
    """In-memory GitHub client fake serving paginated repository lists."""

    def __init__(self) -> None:
        self.repos_by_installation: dict[int, list[GitHubRepositoryInfo]] = {}
        self.token_error: GitHubAPIError | None = None
        self.list_error: GitHubAPIError | None = None
        self.calls: list[tuple[str, int, int | None]] = []
        self.seen_access_tokens: list[str] = []
        self.issued_token = InstallationAccessToken(
            token=FAKE_TOKEN_VALUE,
            expires_at=datetime(2030, 1, 1, tzinfo=UTC),
            permissions={"contents": "read", "metadata": "read"},
        )

    def create_installation_access_token(
        self, installation_id: int
    ) -> InstallationAccessToken:
        self.calls.append(("create_token", installation_id, None))
        if self.token_error is not None:
            raise self.token_error
        return self.issued_token

    def list_installation_repositories_page(
        self,
        installation_id: int,
        *,
        access_token: str,
        page: int = 1,
        per_page: int = 100,
    ) -> GitHubRepositoryPage:
        self.calls.append(("list_page", installation_id, page))
        self.seen_access_tokens.append(access_token)
        if self.list_error is not None:
            raise self.list_error
        all_repos = self.repos_by_installation.get(installation_id, [])
        start = (page - 1) * per_page
        return GitHubRepositoryPage(
            repositories=all_repos[start : start + per_page],
            total_count=len(all_repos),
        )

    def close(self) -> None:
        pass

    def pages_fetched(self, installation_id: int) -> list[int | None]:
        return [
            page
            for name, inst_id, page in self.calls
            if name == "list_page" and inst_id == installation_id
        ]


@pytest.fixture
def fake_github() -> FakeGitHubClient:
    fake = FakeGitHubClient()
    app.dependency_overrides[get_github_client] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_github_client, None)


def _register_user(client: TestClient, email: str) -> tuple[UUID, dict[str, str]]:
    registered = client.post(
        "/api/v1/auth/register", json={"email": email, "password": PASSWORD}
    )
    assert registered.status_code == 201
    user_id = UUID(registered.json()["id"])
    login = client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert login.status_code == 200
    return user_id, {"Authorization": f"Bearer {login.json()['access_token']}"}


def _make_installation(
    db_session: Session, user_id: UUID, github_installation_id: int
) -> GitHubInstallation:
    installation = GitHubInstallation(
        user_id=user_id,
        installation_id=github_installation_id,
        account_login="octo-org",
        account_type="Organization",
    )
    db_session.add(installation)
    db_session.commit()
    db_session.refresh(installation)
    return installation


def _repo_count(db_session: Session) -> int:
    return db_session.scalar(select(func.count()).select_from(Repository)) or 0


# --- Endpoint behaviour ------------------------------------------------------


def test_list_repositories_success_and_sync(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """Listing syncs public+private repos and returns clean metadata."""
    user_id, headers = _register_user(auth_client, "owner@example.com")
    _make_installation(db_session, user_id, 111)
    fake_github.repos_by_installation[111] = [
        make_info(1001, "public-repo"),
        make_info(1002, "secret-repo", is_private=True, description=None),
    ]

    response = auth_client.get(REPOSITORIES_URL, headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 2
    assert body["page"] == 1 and body["per_page"] == 20
    assert body["total_pages"] == 1
    by_name = {item["name"]: item for item in body["items"]}
    assert by_name["public-repo"]["is_private"] is False
    assert by_name["public-repo"]["html_url"] == (
        "https://github.com/octo-org/public-repo"
    )
    assert by_name["public-repo"]["owner_login"] == "octo-org"
    assert by_name["public-repo"]["github_updated_at"].startswith("2026-01-02")
    assert by_name["secret-repo"]["is_private"] is True
    assert by_name["secret-repo"]["description"] is None
    # Auth used an installation token, which is never exposed.
    assert fake_github.seen_access_tokens == [FAKE_TOKEN_VALUE]
    assert FAKE_TOKEN_VALUE not in response.text
    # Metadata was persisted.
    assert _repo_count(db_session) == 2
    rows = db_session.scalars(select(Repository)).all()
    assert {row.user_id for row in rows} == {user_id}
    assert all(row.is_accessible for row in rows)


def test_empty_repository_list(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """An installation with no repositories yields an empty 200 page."""
    user_id, headers = _register_user(auth_client, "owner@example.com")
    _make_installation(db_session, user_id, 111)
    fake_github.repos_by_installation[111] = []

    response = auth_client.get(REPOSITORIES_URL, headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["items"] == [] and body["total"] == 0 and body["total_pages"] == 0


def test_user_without_installations_gets_empty_list(
    auth_client: TestClient, fake_github: FakeGitHubClient
) -> None:
    """Users with no installations get an empty list and no GitHub calls."""
    _, headers = _register_user(auth_client, "lonely@example.com")

    response = auth_client.get(REPOSITORIES_URL, headers=headers)

    assert response.status_code == 200
    assert response.json()["total"] == 0
    assert fake_github.calls == []


def test_endpoint_pagination_parameters(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """page/per_page slice the synced list with correct totals."""
    user_id, headers = _register_user(auth_client, "owner@example.com")
    _make_installation(db_session, user_id, 111)
    fake_github.repos_by_installation[111] = [
        make_info(1, "alpha"),
        make_info(2, "beta"),
        make_info(3, "gamma"),
    ]

    page2 = auth_client.get(f"{REPOSITORIES_URL}?page=2&per_page=2", headers=headers)

    assert page2.status_code == 200
    body = page2.json()
    assert body["total"] == 3 and body["total_pages"] == 2
    assert body["page"] == 2 and body["per_page"] == 2
    assert [item["name"] for item in body["items"]] == ["gamma"]


def test_github_pagination_fetches_all_pages(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """The sync loop walks every GitHub page (100/page) to completion."""
    user_id, headers = _register_user(auth_client, "owner@example.com")
    _make_installation(db_session, user_id, 111)
    fake_github.repos_by_installation[111] = [
        make_info(i, f"repo-{i:03d}") for i in range(1, 251)
    ]

    response = auth_client.get(REPOSITORIES_URL, headers=headers)

    assert response.status_code == 200
    assert response.json()["total"] == 250
    assert fake_github.pages_fetched(111) == [1, 2, 3]
    assert _repo_count(db_session) == 250


def test_sync_updates_existing_without_duplicates(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """A second sync updates changed metadata in place (no duplicates)."""
    user_id, headers = _register_user(auth_client, "owner@example.com")
    _make_installation(db_session, user_id, 111)
    fake_github.repos_by_installation[111] = [
        make_info(1001, "demo", description="old description")
    ]
    assert auth_client.get(REPOSITORIES_URL, headers=headers).status_code == 200
    internal_id = db_session.scalar(select(Repository)).id  # type: ignore[union-attr]

    fake_github.repos_by_installation[111] = [
        make_info(
            1001,
            "demo-renamed",
            description="new description",
            is_private=True,
        )
    ]
    response = auth_client.get(REPOSITORIES_URL, headers=headers)

    assert response.status_code == 200
    item = response.json()["items"][0]
    assert item["id"] == str(internal_id)
    assert item["full_name"] == "octo-org/demo-renamed"
    assert item["description"] == "new description"
    assert item["is_private"] is True
    assert _repo_count(db_session) == 1


def test_inaccessible_repositories_flagged_not_deleted(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """Repos GitHub stops returning are flagged inaccessible, not deleted."""
    user_id, headers = _register_user(auth_client, "owner@example.com")
    _make_installation(db_session, user_id, 111)
    fake_github.repos_by_installation[111] = [make_info(1001, "demo")]
    assert auth_client.get(REPOSITORIES_URL, headers=headers).status_code == 200

    fake_github.repos_by_installation[111] = []
    response = auth_client.get(REPOSITORIES_URL, headers=headers)

    assert response.status_code == 200
    assert response.json()["total"] == 0
    assert _repo_count(db_session) == 1  # historical row preserved
    row = db_session.scalar(select(Repository))
    assert row is not None and row.is_accessible is False


def test_github_api_failure_returns_502(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """A GitHub 500 during listing yields 502 and persists nothing."""
    fake_github.list_error = GitHubAPIError("Server Error", status_code=500)
    user_id, headers = _register_user(auth_client, "owner@example.com")
    _make_installation(db_session, user_id, 111)

    response = auth_client.get(REPOSITORIES_URL, headers=headers)

    assert response.status_code == 502
    assert FAKE_TOKEN_VALUE not in response.text
    assert _repo_count(db_session) == 0


def test_expired_installation_token_returns_502(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """A 401 from token creation (expired/revoked) yields 502, no rows."""
    fake_github.token_error = GitHubAPIError("Bad credentials", status_code=401)
    user_id, headers = _register_user(auth_client, "owner@example.com")
    _make_installation(db_session, user_id, 111)

    response = auth_client.get(REPOSITORIES_URL, headers=headers)

    assert response.status_code == 502
    assert _repo_count(db_session) == 0


def test_rate_limit_returns_429(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """GitHub rate limiting surfaces as HTTP 429 to the caller."""
    fake_github.list_error = GitHubRateLimitError(
        "rate limited", status_code=403, retry_after_seconds=60
    )
    user_id, headers = _register_user(auth_client, "owner@example.com")
    _make_installation(db_session, user_id, 111)

    response = auth_client.get(REPOSITORIES_URL, headers=headers)

    assert response.status_code == 429
    assert response.headers.get("retry-after") == "60"


def test_unauthorized_user_rejected(auth_client: TestClient) -> None:
    """Unauthenticated listing is rejected with 401."""
    assert auth_client.get(REPOSITORIES_URL).status_code == 401


def test_cross_user_installation_isolation(
    auth_client: TestClient, db_session: Session, fake_github: FakeGitHubClient
) -> None:
    """User A only ever syncs/sees repositories from A's installations."""
    user_a, headers_a = _register_user(auth_client, "a@example.com")
    user_b, _ = _register_user(auth_client, "b@example.com")
    _make_installation(db_session, user_a, 111)
    installation_b = _make_installation(db_session, user_b, 222)
    # B already has a synced repository in the database.
    db_session.add(
        Repository(
            user_id=user_b,
            github_installation_id=installation_b.id,
            github_repo_id=2002,
            name="b-secret",
            full_name="octo-org/b-secret",
            is_private=True,
            is_accessible=True,
        )
    )
    db_session.commit()

    fake_github.repos_by_installation[111] = [make_info(1001, "a-repo")]
    fake_github.repos_by_installation[222] = [make_info(2002, "b-secret")]

    response = auth_client.get(REPOSITORIES_URL, headers=headers_a)

    assert response.status_code == 200
    names = [item["name"] for item in response.json()["items"]]
    assert names == ["a-repo"]
    touched = {inst_id for _, inst_id, _ in fake_github.calls}
    assert touched == {111}  # B's installation was never accessed


# --- Client: paginated listing (mocked transport) ----------------------------


@pytest.fixture
def github_client_settings(tmp_path: Path) -> Settings:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )
    key_path = tmp_path / "key.pem"
    key_path.write_bytes(pem)
    return Settings(
        _env_file=None, github_app_id=12345, github_private_key_path=key_path
    )


def test_list_repositories_page_client_mocked(
    github_client_settings: Settings,
) -> None:
    """Client sends the installation token and parses repo metadata."""
    captured: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["authorization"] = request.headers.get("Authorization", "")
        return httpx.Response(
            200,
            json={
                "total_count": 1,
                "repository_selection": "all",
                "repositories": [
                    {
                        "id": 4242,
                        "name": "demo",
                        "full_name": "octo-org/demo",
                        "description": "Demo repo",
                        "private": True,
                        "default_branch": "main",
                        "html_url": "https://github.com/octo-org/demo",
                        "owner": {"login": "octo-org", "type": "Organization"},
                        "updated_at": "2026-01-02T03:04:05Z",
                    }
                ],
            },
        )

    client = GitHubClient(
        github_client_settings, transport=httpx.MockTransport(handler)
    )
    page = client.list_installation_repositories_page(
        111, access_token="ghs_passed_in_token", page=2, per_page=50
    )

    assert captured["url"].endswith("/installation/repositories?page=2&per_page=50")
    assert captured["authorization"] == "Bearer ghs_passed_in_token"
    assert page.total_count == 1
    repo = page.repositories[0]
    assert repo.github_repo_id == 4242
    assert repo.full_name == "octo-org/demo"
    assert repo.is_private is True
    assert repo.owner_login == "octo-org"
    assert repo.updated_at is not None and repo.updated_at.year == 2026


def test_list_repositories_rate_limit_client_mocked(
    github_client_settings: Settings,
) -> None:
    """403 with exhausted quota raises GitHubRateLimitError."""

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            403,
            json={"message": "API rate limit exceeded"},
            headers={"x-ratelimit-remaining": "0", "retry-after": "120"},
        )

    client = GitHubClient(
        github_client_settings, transport=httpx.MockTransport(handler)
    )
    with pytest.raises(GitHubRateLimitError) as exc_info:
        client.list_installation_repositories_page(111, access_token="ghs_whatever")
    assert exc_info.value.status_code == 403
    assert exc_info.value.retry_after_seconds == 120
