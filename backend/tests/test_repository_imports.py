"""Repository import API + creation-service tests (mocked GitHub API)."""

from datetime import UTC, datetime
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.api.v1.repository_imports as imports_module
from app.adapters.github_client import (
    GitHubAPIError,
    GitHubRateLimitError,
    GitHubRepositoryInfo,
    InstallationAccessToken,
)
from app.api.deps import get_github_client
from app.main import app
from app.models.github_installation import GitHubInstallation
from app.models.repository import Repository
from app.models.repository_import import RepositoryImport, RepositoryImportStatus

PASSWORD = "supersecret-password"
FAKE_TOKEN_VALUE = "ghs_fake_token_must_not_leak"
SHA = "a" * 40
OTHER_SHA = "b" * 40


class FakeGitHubClient:
    """In-memory fake: token minting, repo fetch, branch-head resolution."""

    def __init__(self) -> None:
        self.token_error: Exception | None = None
        self.repo_error: Exception | None = None
        self.branch_error: Exception | None = None
        self.branch_sha = SHA
        self.repo_id = 424242
        self.calls: list[str] = []
        self.issued_token = InstallationAccessToken(
            token=FAKE_TOKEN_VALUE,
            expires_at=datetime(2030, 1, 1, tzinfo=UTC),
            permissions={"contents": "read", "metadata": "read"},
        )

    def create_installation_access_token(
        self, installation_id: int
    ) -> InstallationAccessToken:
        self.calls.append("create_token")
        if self.token_error:
            raise self.token_error
        return self.issued_token

    def get_repository(
        self, owner: str, repo: str, *, access_token: str
    ) -> GitHubRepositoryInfo:
        self.calls.append("get_repository")
        if self.repo_error:
            raise self.repo_error
        return GitHubRepositoryInfo(
            github_repo_id=self.repo_id,
            name=repo,
            full_name=f"{owner}/{repo}",
            is_private=True,
            default_branch="main",
            html_url=f"https://github.com/{owner}/{repo}",
            owner_login=owner,
        )

    def get_branch_head_sha(
        self, owner: str, repo: str, branch: str, *, access_token: str
    ) -> str:
        self.calls.append(f"branch:{branch}")
        if self.branch_error:
            raise self.branch_error
        return self.branch_sha

    def close(self) -> None:
        pass


class FakeTask:
    """Records .delay() calls instead of touching a broker."""

    def __init__(self) -> None:
        self.delays: list[str] = []

    def delay(self, import_id: str) -> object:
        self.delays.append(import_id)
        return type("R", (), {"id": "celery-task-123"})()


@pytest.fixture
def fake_github() -> FakeGitHubClient:
    fake = FakeGitHubClient()
    app.dependency_overrides[get_github_client] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_github_client, None)


@pytest.fixture
def fake_task(monkeypatch: pytest.MonkeyPatch) -> FakeTask:
    fake = FakeTask()
    monkeypatch.setattr(imports_module, "import_repository", fake)
    return fake


def _register(client: TestClient, email: str) -> tuple[UUID, dict[str, str]]:
    registered = client.post(
        "/api/v1/auth/register", json={"email": email, "password": PASSWORD}
    )
    assert registered.status_code == 201
    login = client.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    )
    assert login.status_code == 200
    return UUID(registered.json()["id"]), {
        "Authorization": f"Bearer {login.json()['access_token']}"
    }


def _make_repo(
    db: Session,
    user_id: UUID,
    *,
    default_branch: str | None = "main",
    is_accessible: bool = True,
    installation_id: int = 111,
) -> Repository:
    installation = GitHubInstallation(
        user_id=user_id, installation_id=installation_id, account_login="octo-org"
    )
    db.add(installation)
    db.flush()
    repo = Repository(
        user_id=user_id,
        github_installation_id=installation.id,
        github_repo_id=424242,
        name="demo",
        full_name="octo-org/demo",
        is_private=True,
        default_branch=default_branch,
        html_url="https://github.com/octo-org/demo",
        owner_login="octo-org",
        is_accessible=is_accessible,
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)
    return repo


def _imports_url(repository_id: UUID) -> str:
    return f"/api/v1/github/repositories/{repository_id}/imports"


def _job_count(db: Session) -> int:
    return db.scalar(select(func.count()).select_from(RepositoryImport)) or 0


# --- Start import ---------------------------------------------------------------


def test_start_import_success_202(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)

    response = auth_client.post(_imports_url(repo.id), json={}, headers=headers)

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "PENDING"
    assert body["repository_id"] == str(repo.id)
    assert body["branch"] == "main"  # resolved from the repository default
    assert body["commit_sha"] == SHA
    assert body["started_at"] is None and body["completed_at"] is None
    assert FAKE_TOKEN_VALUE not in response.text
    assert "workspace" not in response.text
    assert fake_task.delays == [body["id"]]
    job = db_session.get(RepositoryImport, UUID(body["id"]))
    assert job is not None and job.celery_task_id == "celery-task-123"
    assert job.status == RepositoryImportStatus.PENDING


def test_start_import_explicit_branch(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)

    response = auth_client.post(
        _imports_url(repo.id), json={"branch": "release/1.0"}, headers=headers
    )

    assert response.status_code == 202
    assert response.json()["branch"] == "release/1.0"
    assert "branch:release/1.0" in fake_github.calls


def test_start_import_unauthenticated(auth_client: TestClient) -> None:
    response = auth_client.post(_imports_url(UUID(int=1)), json={})
    assert response.status_code == 401


def test_start_import_other_users_repository_404(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    owner_id, _ = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, owner_id)
    _, headers = _register(auth_client, "intruder@example.com")

    response = auth_client.post(_imports_url(repo.id), json={}, headers=headers)

    assert response.status_code == 404
    assert fake_github.calls == []  # ownership checked before any GitHub call
    assert _job_count(db_session) == 0


def test_start_import_unknown_repository_404(
    auth_client: TestClient, fake_github: FakeGitHubClient, fake_task: FakeTask
) -> None:
    _, headers = _register(auth_client, "owner@example.com")
    response = auth_client.post(_imports_url(UUID(int=99)), json={}, headers=headers)
    assert response.status_code == 404
    assert fake_github.calls == []


def test_start_import_inaccessible_repository_404(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id, is_accessible=False)

    response = auth_client.post(_imports_url(repo.id), json={}, headers=headers)

    assert response.status_code == 404
    assert _job_count(db_session) == 0


@pytest.mark.parametrize("branch", ["../etc", "-evil", "a..b", "a:b", "a b\t", "/abs"])
def test_start_import_invalid_branch_422(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
    branch: str,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    response = auth_client.post(
        _imports_url(repo.id), json={"branch": branch}, headers=headers
    )
    assert response.status_code == 422
    assert _job_count(db_session) == 0


def test_start_import_no_default_branch_400(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id, default_branch=None)

    response = auth_client.post(_imports_url(repo.id), json={}, headers=headers)

    assert response.status_code == 400
    assert fake_github.calls == []


def test_start_import_github_repo_not_accessible_404(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    """GitHub 404 (installation lost access) maps to 404, no job created."""
    fake_github.repo_error = GitHubAPIError("Not Found", status_code=404)
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)

    response = auth_client.post(_imports_url(repo.id), json={}, headers=headers)

    assert response.status_code == 404
    assert _job_count(db_session) == 0


def test_start_import_github_500_returns_502(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    fake_github.branch_error = GitHubAPIError("Server Error", status_code=500)
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)

    response = auth_client.post(_imports_url(repo.id), json={}, headers=headers)

    assert response.status_code == 502
    assert FAKE_TOKEN_VALUE not in response.text
    assert _job_count(db_session) == 0


def test_start_import_rate_limited_429(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    fake_github.token_error = GitHubRateLimitError(
        "rate limited", status_code=403, retry_after_seconds=45
    )
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)

    response = auth_client.post(_imports_url(repo.id), json={}, headers=headers)

    assert response.status_code == 429
    assert response.headers.get("retry-after") == "45"
    assert _job_count(db_session) == 0


def test_start_import_invalid_sha_from_github_502(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    fake_github.branch_sha = "not-a-sha"
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)

    response = auth_client.post(_imports_url(repo.id), json={}, headers=headers)

    assert response.status_code == 502
    assert _job_count(db_session) == 0


def test_duplicate_active_import_returns_existing_200(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    """Second POST for same repo+commit returns the same job, queues once."""
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)

    first = auth_client.post(_imports_url(repo.id), json={}, headers=headers)
    second = auth_client.post(_imports_url(repo.id), json={}, headers=headers)

    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert fake_task.delays == [first.json()["id"]]
    assert _job_count(db_session) == 1


def test_database_partial_unique_index_blocks_duplicate_active(
    db_session: Session,
) -> None:
    """DB-level backstop: two ACTIVE imports for same repo+SHA cannot coexist."""
    from app.models.user import User as _User  # local to keep fixture simple

    user = _User(email="db@example.com", password_hash="x")
    db_session.add(user)
    db_session.flush()
    repo = _make_repo(db_session, user.id)
    db_session.add(
        RepositoryImport(
            repository_id=repo.id,
            user_id=user.id,
            status=RepositoryImportStatus.PENDING,
            branch="main",
            commit_sha=SHA,
        )
    )
    db_session.commit()

    db_session.add(
        RepositoryImport(
            repository_id=repo.id,
            user_id=user.id,
            status=RepositoryImportStatus.PROCESSING,
            branch="main",
            commit_sha=SHA,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # A different commit, or a terminal duplicate, is allowed.
    db_session.add(
        RepositoryImport(
            repository_id=repo.id,
            user_id=user.id,
            status=RepositoryImportStatus.COMPLETED,
            branch="main",
            commit_sha=SHA,
        )
    )
    db_session.commit()


# --- Status / latest ----------------------------------------------------------


def _completed_job(
    db: Session, user_id: UUID, repo: Repository, *, day: int = 2
) -> RepositoryImport:
    job = RepositoryImport(
        repository_id=repo.id,
        user_id=user_id,
        status=RepositoryImportStatus.COMPLETED,
        branch="main",
        commit_sha=OTHER_SHA,
        workspace_id="a" * 32,
        file_count=3,
        size_bytes=123,
        started_at=datetime(2026, 1, day, tzinfo=UTC),
        completed_at=datetime(2026, 1, day, 0, 1, tzinfo=UTC),
        created_at=datetime(2026, 1, day, tzinfo=UTC),
        updated_at=datetime(2026, 1, day, 0, 1, tzinfo=UTC),
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def test_get_import_status(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    job = _completed_job(db_session, user_id, repo)

    response = auth_client.get(f"{_imports_url(repo.id)}/{job.id}", headers=headers)

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "COMPLETED"
    assert body["commit_sha"] == OTHER_SHA
    assert body["file_count"] == 3 and body["size_bytes"] == 123
    assert body["completed_at"] is not None
    # Internal storage identifiers/paths are never exposed.
    assert "workspace" not in response.text
    assert "a" * 32 not in response.text


def test_get_import_status_cross_user_404(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    user_id, _ = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    job = _completed_job(db_session, user_id, repo)
    _, headers = _register(auth_client, "intruder@example.com")

    response = auth_client.get(f"{_imports_url(repo.id)}/{job.id}", headers=headers)

    assert response.status_code == 404


def test_get_import_status_unknown_import_404(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)

    response = auth_client.get(
        f"{_imports_url(repo.id)}/{UUID(int=7)}", headers=headers
    )

    assert response.status_code == 404


def test_get_latest_import_none_404(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    # A PENDING job exists, but no COMPLETED one.
    db_session.add(
        RepositoryImport(
            repository_id=repo.id,
            user_id=user_id,
            status=RepositoryImportStatus.PENDING,
            branch="main",
            commit_sha=SHA,
        )
    )
    db_session.commit()

    response = auth_client.get(f"{_imports_url(repo.id)}/latest", headers=headers)

    assert response.status_code == 404


def test_get_latest_import_returns_most_recent_completed(
    auth_client: TestClient,
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_task: FakeTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    _completed_job(db_session, user_id, repo, day=2)
    latest = _completed_job(db_session, user_id, repo, day=3)

    response = auth_client.get(f"{_imports_url(repo.id)}/latest", headers=headers)

    assert response.status_code == 200
    assert response.json()["id"] == str(latest.id)
