"""Celery repository-import task + execution-service tests (all mocked)."""

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from app.adapters.github_client import (
    GitHubAPIError,
    GitHubRateLimitError,
    InstallationAccessToken,
)
from app.core.config import Settings
from app.models.github_installation import GitHubInstallation
from app.models.repository import Repository
from app.models.repository_import import RepositoryImport, RepositoryImportStatus
from app.models.user import User
from app.services import repository_import_service as import_service
from app.services.repository_clone_service import (
    CloneFailedError,
    CloneResult,
    CloneTimeoutError,
    CommitShaMismatchError,
)
from app.workers import repository_import_tasks as tasks_module

SHA = "c" * 40
FAKE_TOKEN = "ghs_fake_token_must_not_leak"


class FakeGitHubClient:
    def __init__(self) -> None:
        self.token_error: Exception | None = None
        self.issued = InstallationAccessToken(
            token=FAKE_TOKEN,
            expires_at=datetime(2030, 1, 1, tzinfo=UTC),
            permissions={"contents": "read"},
        )
        self.closed = False

    def create_installation_access_token(
        self, installation_id: int
    ) -> InstallationAccessToken:
        if self.token_error:
            raise self.token_error
        return self.issued

    def close(self) -> None:
        self.closed = True


class FakeCloneExecutor:
    """Creates a real (tiny) workspace so cleanup/completion are observable."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.error: Exception | None = None
        self.clone_calls: list[dict[str, object]] = []
        self.cleaned: list[str] = []

    def new_workspace_id(self) -> str:
        return uuid4().hex

    def workspace_path(self, workspace_id: str) -> Path:
        return self.root / workspace_id

    def clone(
        self,
        *,
        clone_url: str,
        commit_sha: str,
        access_token: str | None,
        workspace_id: str,
    ) -> CloneResult:
        self.clone_calls.append(
            {
                "url": clone_url,
                "sha": commit_sha,
                "token": access_token,
                "ws": workspace_id,
            }
        )
        workspace = self.workspace_path(workspace_id)
        workspace.mkdir(parents=True, exist_ok=True)
        (workspace / "app.py").write_text("print('hi')\n", encoding="utf-8")
        if self.error is not None:
            raise self.error
        return CloneResult(
            workspace_id=workspace_id,
            workspace_path=workspace,
            file_count=1,
            size_bytes=12,
        )

    def cleanup(self, workspace_id: str) -> None:
        self.cleaned.append(workspace_id)
        import shutil

        shutil.rmtree(self.workspace_path(workspace_id), ignore_errors=True)


def _seed(
    db: Session, *, status: str = RepositoryImportStatus.PENDING
) -> RepositoryImport:
    user = User(email=f"u-{uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    installation = GitHubInstallation(
        user_id=user.id, installation_id=111, account_login="octo-org"
    )
    db.add(installation)
    db.flush()
    repo = Repository(
        user_id=user.id,
        github_installation_id=installation.id,
        github_repo_id=424242,
        name="demo",
        full_name="octo-org/demo",
        is_private=True,
        default_branch="main",
        owner_login="octo-org",
    )
    db.add(repo)
    db.flush()
    job = RepositoryImport(
        repository_id=repo.id,
        user_id=user.id,
        status=status,
        branch="main",
        commit_sha=SHA,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


@pytest.fixture
def fake_github() -> FakeGitHubClient:
    return FakeGitHubClient()


@pytest.fixture
def fake_clone(tmp_path: Path) -> FakeCloneExecutor:
    return FakeCloneExecutor(tmp_path / "imports")


def _execute(
    db: Session,
    job_id: UUID,
    fake_github: FakeGitHubClient,
    fake_clone: FakeCloneExecutor,
) -> RepositoryImport | None:
    return import_service.execute_repository_import(
        db,
        job_id,
        github_client_factory=lambda: fake_github,
        clone_executor=fake_clone,  # type: ignore[arg-type]
        settings=Settings(_env_file=None),
    )


# --- Execution service ----------------------------------------------------------


def test_execute_success_completes_with_workspace(
    db_session: Session, fake_github: FakeGitHubClient, fake_clone: FakeCloneExecutor
) -> None:
    job = _seed(db_session)

    result = _execute(db_session, job.id, fake_github, fake_clone)

    assert result is not None and result.status == RepositoryImportStatus.COMPLETED
    assert result.started_at is not None and result.completed_at is not None
    assert result.file_count == 1 and result.size_bytes == 12
    assert result.error_message is None
    assert result.workspace_id is not None
    assert (fake_clone.workspace_path(result.workspace_id) / "app.py").exists()
    # Token was passed to the executor only, never persisted.
    assert fake_clone.clone_calls[0]["token"] == FAKE_TOKEN
    assert FAKE_TOKEN not in (result.error_message or "")
    assert fake_clone.cleaned == []


def test_execute_clone_failure_marks_failed_and_cleans_up(
    db_session: Session, fake_github: FakeGitHubClient, fake_clone: FakeCloneExecutor
) -> None:
    fake_clone.error = CloneFailedError("boom")
    job = _seed(db_session)

    result = _execute(db_session, job.id, fake_github, fake_clone)

    assert result is not None and result.status == RepositoryImportStatus.FAILED
    assert result.completed_at is not None
    assert result.error_message == "Repository clone failed"
    assert result.workspace_id in fake_clone.cleaned
    assert not fake_clone.workspace_path(result.workspace_id).exists()  # type: ignore[arg-type]


def test_execute_sha_mismatch_message(
    db_session: Session, fake_github: FakeGitHubClient, fake_clone: FakeCloneExecutor
) -> None:
    fake_clone.error = CommitShaMismatchError("nope")
    job = _seed(db_session)

    result = _execute(db_session, job.id, fake_github, fake_clone)

    assert result is not None
    assert "did not match" in (result.error_message or "")


def test_execute_timeout_is_transient_and_resets_pending(
    db_session: Session, fake_github: FakeGitHubClient, fake_clone: FakeCloneExecutor
) -> None:
    fake_clone.error = CloneTimeoutError("timed out")
    job = _seed(db_session)

    with pytest.raises(import_service.TransientImportError):
        _execute(db_session, job.id, fake_github, fake_clone)

    db_session.refresh(job)
    assert job.status == RepositoryImportStatus.PENDING
    assert job.started_at is None

    # Retry succeeds with a healthy executor.
    fake_clone.error = None
    result = _execute(db_session, job.id, fake_github, fake_clone)
    assert result is not None and result.status == RepositoryImportStatus.COMPLETED


def test_execute_github_5xx_is_transient(
    db_session: Session, fake_github: FakeGitHubClient, fake_clone: FakeCloneExecutor
) -> None:
    fake_github.token_error = GitHubAPIError("Server Error", status_code=500)
    job = _seed(db_session)

    with pytest.raises(import_service.TransientImportError):
        _execute(db_session, job.id, fake_github, fake_clone)

    db_session.refresh(job)
    assert job.status == RepositoryImportStatus.PENDING
    assert fake_clone.clone_calls == []


def test_execute_github_rate_limit_is_transient(
    db_session: Session, fake_github: FakeGitHubClient, fake_clone: FakeCloneExecutor
) -> None:
    fake_github.token_error = GitHubRateLimitError("limited", status_code=403)
    job = _seed(db_session)

    with pytest.raises(import_service.TransientImportError):
        _execute(db_session, job.id, fake_github, fake_clone)

    db_session.refresh(job)
    assert job.status == RepositoryImportStatus.PENDING


def test_execute_github_4xx_is_permanent_failure(
    db_session: Session, fake_github: FakeGitHubClient, fake_clone: FakeCloneExecutor
) -> None:
    fake_github.token_error = GitHubAPIError("Bad credentials", status_code=401)
    job = _seed(db_session)

    result = _execute(db_session, job.id, fake_github, fake_clone)

    assert result is not None and result.status == RepositoryImportStatus.FAILED
    assert fake_clone.clone_calls == []


def test_execute_processing_job_is_not_double_executed(
    db_session: Session, fake_github: FakeGitHubClient, fake_clone: FakeCloneExecutor
) -> None:
    job = _seed(db_session, status=RepositoryImportStatus.PROCESSING)

    result = _execute(db_session, job.id, fake_github, fake_clone)

    assert result is not None and result.status == RepositoryImportStatus.PROCESSING
    assert fake_clone.clone_calls == []


def test_execute_completed_job_is_noop(
    db_session: Session, fake_github: FakeGitHubClient, fake_clone: FakeCloneExecutor
) -> None:
    job = _seed(db_session, status=RepositoryImportStatus.COMPLETED)

    result = _execute(db_session, job.id, fake_github, fake_clone)

    assert result is not None and result.status == RepositoryImportStatus.COMPLETED
    assert fake_clone.clone_calls == []


def test_execute_missing_job_returns_none(
    db_session: Session, fake_github: FakeGitHubClient, fake_clone: FakeCloneExecutor
) -> None:
    assert _execute(db_session, UUID(int=12345), fake_github, fake_clone) is None


# --- Celery task (eager) ----------------------------------------------------------


@pytest.fixture
def task_seams(
    db_session: Session,
    fake_github: FakeGitHubClient,
    fake_clone: FakeCloneExecutor,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[FakeGitHubClient, FakeCloneExecutor]:
    monkeypatch.setattr(tasks_module, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(tasks_module, "_make_github_client", lambda: fake_github)
    monkeypatch.setattr(tasks_module, "_make_clone_executor", lambda: fake_clone)
    return fake_github, fake_clone


def test_celery_task_success_eager(
    db_session: Session,
    task_seams: tuple[FakeGitHubClient, FakeCloneExecutor],
    eager_celery: None,
) -> None:
    job = _seed(db_session)
    job_id = job.id

    result = tasks_module.import_repository.delay(str(job_id))
    payload = result.get(timeout=10)

    assert payload == {"import_id": str(job_id), "status": "COMPLETED"}
    persisted = db_session.get(RepositoryImport, job_id)
    assert persisted is not None
    assert persisted.status == RepositoryImportStatus.COMPLETED


def test_celery_task_clone_failure_eager(
    db_session: Session,
    task_seams: tuple[FakeGitHubClient, FakeCloneExecutor],
    eager_celery: None,
) -> None:
    fake_clone = task_seams[1]
    fake_clone.error = CloneFailedError("boom")
    job = _seed(db_session)
    job_id = job.id

    result = tasks_module.import_repository.delay(str(job_id))
    payload = result.get(timeout=10)

    assert payload["status"] == "FAILED"
    persisted = db_session.get(RepositoryImport, job_id)
    assert persisted is not None
    assert persisted.status == RepositoryImportStatus.FAILED
    assert persisted.completed_at is not None
    assert FAKE_TOKEN not in (persisted.error_message or "")


def test_celery_task_transient_exhausted_retries_mark_failed(
    db_session: Session,
    task_seams: tuple[FakeGitHubClient, FakeCloneExecutor],
    eager_celery: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """With max_retries=0, a transient failure terminally fails the job."""
    fake_clone = task_seams[1]
    fake_clone.error = CloneTimeoutError("timed out")
    real_settings = Settings(_env_file=None, repository_import_max_retries=0)
    monkeypatch.setattr(tasks_module, "get_settings", lambda: real_settings)
    job = _seed(db_session)
    job_id = job.id

    result = tasks_module.import_repository.delay(str(job_id))
    payload = result.get(timeout=10)

    assert payload["status"] == "FAILED"
    persisted = db_session.get(RepositoryImport, job_id)
    assert persisted is not None
    assert persisted.status == RepositoryImportStatus.FAILED
    assert "retries" in (persisted.error_message or "")


def test_celery_task_registered() -> None:
    from app.workers.celery_app import celery_app

    assert "app.workers.repository_import_tasks.import_repository" in celery_app.tasks
