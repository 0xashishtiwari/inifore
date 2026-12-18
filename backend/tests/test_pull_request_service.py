"""Pull-request service tests with a fake GitHub client."""

import base64
from pathlib import Path
from uuid import uuid4

from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.github_installation import GitHubInstallation
from app.models.monitored_api import (
    ApiChangeEvent,
    MonitoredAPI,
    PullRequestRecord,
)
from app.models.repository import Repository
from app.models.user import User
from app.services import pull_request_service as pr_service


class FakeToken:
    token = "fake-installation-token"
    expires_at = None

    def __init__(self) -> None:
        self.permissions: dict[str, str] = {}


class FakeGitHubClient:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.file_content: str | None = None
        self.file_branch: str | None = None
        self.pr_args: dict | None = None

    def create_installation_access_token(self, installation_id: int):
        self.calls.append(f"token:{installation_id}")
        return FakeToken()

    def get_branch_head_sha(self, owner, repo, branch, *, access_token):
        self.calls.append(f"sha:{branch}")
        return "base-sha-123"

    def create_branch_ref(self, owner, repo, branch, sha, *, access_token):
        self.calls.append(f"branch:{branch}@{sha}")

    def get_file_sha(self, owner, repo, path, *, ref, access_token):
        self.calls.append(f"file-sha:{path}@{ref}")

    def create_or_update_file(self, owner, repo, path, *, content_base64, message, branch, sha, access_token):
        self.calls.append(f"put:{path}@{branch}")
        self.file_content = base64.b64decode(content_base64).decode("utf-8")
        self.file_branch = branch
        return "commit-sha-456"

    def create_pull_request(self, owner, repo, *, title, head, base, body, access_token):
        self.calls.append(f"pr:{head}->{base}")
        self.pr_args = {"title": title, "head": head, "base": base, "body": body}
        return 7, "https://github.com/octo-org/demo/pull/7"

    def close(self) -> None:
        pass


def _github_settings() -> Settings:
    return Settings(
        _env_file=None,
        gemini_api_key=None,
        github_app_id=123,
        github_app_client_id="client-id",
        github_app_client_secret="secret",
        github_app_slug="inifore-app",
        github_private_key_path=Path("secrets/github-app-private-key.pem"),
    )


def _make_event(db: Session) -> ApiChangeEvent:
    user = User(email=f"pr-{uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    installation = GitHubInstallation(
        user_id=user.id, installation_id=555, account_login="octo-org"
    )
    db.add(installation)
    db.flush()
    repo = Repository(
        user_id=user.id,
        github_installation_id=installation.id,
        github_repo_id=777,
        name="demo",
        full_name="octo-org/demo",
        default_branch="main",
        owner_login="octo-org",
    )
    db.add(repo)
    db.flush()
    api = MonitoredAPI(
        user_id=user.id,
        repository_id=repo.id,
        integration_key="sdk:stripe",
        service_name="Stripe",
        category="API_INTEGRATION",
        approval_status="APPROVED",
        monitoring_status="ACTIVE",
        approved_snapshot={
            "operations": [
                {
                    "operation": "charges.create",
                    "endpoint": None,
                    "source_file": "src/pay.py",
                    "line_number": 12,
                }
            ]
        },
    )
    db.add(api)
    db.flush()
    event = ApiChangeEvent(
        monitored_api_id=api.id,
        repository_id=repo.id,
        user_id=user.id,
        change_type="OPENAPI_CHANGED",
        severity="BREAKING",
        summary="Stripe API contract changed (1 breaking)",
        details=[
            {
                "kind": "endpoint_removed",
                "path": "/v1/legacy",
                "breaking": True,
                "detail": "Endpoint /v1/legacy was removed",
            }
        ],
        status="NEW",
    )
    db.add(event)
    db.commit()
    db.refresh(event)
    return event


def test_create_pr_for_breaking_change(db_session: Session) -> None:
    event = _make_event(db_session)
    fake = FakeGitHubClient()

    record = pr_service.create_pr_for_change(
        db_session,
        event,
        settings=_github_settings(),
        github_client_factory=lambda settings: fake,
    )

    assert record.status == "CREATED"
    assert record.pr_number == 7
    assert record.pr_url == "https://github.com/octo-org/demo/pull/7"
    assert record.commit_sha == "commit-sha-456"
    assert record.branch_name.startswith("inifore/api-change-stripe-")
    assert record.base_branch == "main"
    assert fake.file_branch == record.branch_name
    assert "Endpoint /v1/legacy was removed" in (fake.file_content or "")
    assert "src/pay.py:12" in (fake.file_content or "")
    assert fake.pr_args is not None
    assert fake.pr_args["head"] == record.branch_name

    db_session.refresh(event)
    assert event.status == "PR_CREATED"

    # Idempotent: a second call returns the existing CREATED record and
    # never touches GitHub again.
    calls_before = list(fake.calls)

    def exploding_factory(settings):
        raise AssertionError("GitHub client must not be constructed again")

    again = pr_service.create_pr_for_change(
        db_session,
        event,
        settings=_github_settings(),
        github_client_factory=exploding_factory,
    )
    assert again.id == record.id
    assert fake.calls == calls_before


def test_pr_skipped_when_github_not_configured(db_session: Session) -> None:
    event = _make_event(db_session)
    settings = Settings(_env_file=None, gemini_api_key=None)
    record = pr_service.create_pr_for_change(db_session, event, settings=settings)
    assert record.status == "SKIPPED"
    assert "not configured" in (record.error_message or "")
    db_session.refresh(event)
    assert event.status == "NEW"  # user can retry after configuring GitHub


def test_pr_failure_is_recorded(db_session: Session) -> None:
    from app.adapters.github_client import GitHubAPIError

    event = _make_event(db_session)

    class BrokenClient(FakeGitHubClient):
        def create_pull_request(self, *args, **kwargs):
            raise GitHubAPIError("Validation Failed: no commits between", status_code=422)

    record = pr_service.create_pr_for_change(
        db_session,
        event,
        settings=_github_settings(),
        github_client_factory=lambda settings: BrokenClient(),
    )
    assert record.status == "FAILED"
    assert "Validation Failed" in (record.error_message or "")
    db_session.refresh(event)
    assert event.status == "PR_FAILED"
    assert db_session.query(PullRequestRecord).count() == 1
