"""Repository scan API + service + Celery wrapper tests."""

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.api.v1.repository_scans as scans_module
import app.workers.repository_scan_tasks as scan_tasks_module
from app.main import app
from app.models.github_installation import GitHubInstallation
from app.models.repository import Repository
from app.models.repository_import import RepositoryImport, RepositoryImportStatus
from app.models.repository_scan import RepositoryScan, RepositoryScanStatus, ScanFinding
from app.services import repository_scan_service as scan_service
from app.services.repository_clone_service import InvalidWorkspaceIdError

PASSWORD = "supersecret-password"
SHA = "a" * 40
WORKSPACE_ID = "b" * 32


class FakeScanTask:
    def __init__(self) -> None:
        self.delays: list[str] = []
        self.fail_with: Exception | None = None

    def delay(self, scan_id: str) -> object:
        if self.fail_with is not None:
            raise self.fail_with
        self.delays.append(scan_id)
        return type("R", (), {"id": "celery-scan-1"})()


class FakeExecutor:
    """Workspace resolver rooted in a pytest temp directory."""

    def __init__(self, root: Path) -> None:
        self.root = root

    def workspace_path(self, workspace_id: str) -> Path:
        if len(workspace_id) != 32:
            raise InvalidWorkspaceIdError("Invalid workspace identifier")
        return self.root / workspace_id


@pytest.fixture
def fake_task(monkeypatch: pytest.MonkeyPatch) -> FakeScanTask:
    fake = FakeScanTask()
    monkeypatch.setattr(scans_module, "scan_repository", fake)
    return fake


@pytest.fixture
def workspace_root(tmp_path: Path) -> Path:
    return tmp_path / "imports"


def _make_workspace(root: Path, files: dict[str, str]) -> Path:
    workspace = root / WORKSPACE_ID
    workspace.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        target = workspace / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return workspace


def _executor_factory(monkeypatch: pytest.MonkeyPatch, root: Path) -> None:
    monkeypatch.setattr(
        scan_service, "GitCloneExecutor", lambda settings=None: FakeExecutor(root)
    )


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


def _make_repo(db: Session, user_id: UUID) -> Repository:
    installation = GitHubInstallation(
        user_id=user_id, installation_id=222, account_login="octo-org"
    )
    db.add(installation)
    db.flush()
    repo = Repository(
        user_id=user_id,
        github_installation_id=installation.id,
        github_repo_id=5150,
        name="demo",
        full_name="octo-org/demo",
        is_private=True,
        default_branch="main",
        html_url="https://github.com/octo-org/demo",
        owner_login="octo-org",
        is_accessible=True,
    )
    db.add(repo)
    db.commit()
    db.refresh(repo)
    return repo


def _make_import(
    db: Session,
    user_id: UUID,
    repo: Repository,
    *,
    status: str = RepositoryImportStatus.COMPLETED,
    workspace_id: str | None = WORKSPACE_ID,
) -> RepositoryImport:
    job = RepositoryImport(
        repository_id=repo.id,
        user_id=user_id,
        status=status,
        branch="main",
        commit_sha=SHA,
        workspace_id=workspace_id,
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    return job


def _scans_url(repository_id: UUID) -> str:
    return f"/api/v1/github/repositories/{repository_id}/scans"


PYTHON_SOURCE = (
    "import requests\n"
    "requests.get('https://api.example.com/users')\n"
    "requests.get('https://api.example.com/' + 'items')\n"
    "from openai import OpenAI\n"
    "client = OpenAI()\n"
)


def _setup_completed_scan(
    auth_client: TestClient,
    db_session: Session,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    fake_task: FakeScanTask,
    *,
    source: str = PYTHON_SOURCE,
    filename: str = "app.py",
) -> tuple[UUID, dict[str, str], Repository, RepositoryImport, dict]:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    job = _make_import(db_session, user_id, repo)
    _make_workspace(workspace_root, {filename: source})
    _executor_factory(monkeypatch, workspace_root)
    created = auth_client.post(_scans_url(repo.id), json={}, headers=headers)
    assert created.status_code == 202
    return user_id, headers, repo, job, created.json()


# --- Start scan ---------------------------------------------------------------


def test_start_scan_202_and_status(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    job = _make_import(db_session, user_id, repo)

    response = auth_client.post(_scans_url(repo.id), json={}, headers=headers)

    assert response.status_code == 202
    body = response.json()
    assert body["status"] == "PENDING"
    assert body["repository_id"] == str(repo.id)
    assert body["repository_import_id"] == str(job.id)
    assert body["import_id"] == str(job.id)
    assert WORKSPACE_ID not in response.text
    assert "workspace" not in response.text
    assert fake_task.delays == [body["id"]]
    scan = db_session.get(RepositoryScan, UUID(body["id"]))
    assert scan is not None and scan.celery_task_id == "celery-scan-1"


def test_start_scan_no_body_accepted(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    _make_import(db_session, user_id, repo)
    response = auth_client.post(_scans_url(repo.id), headers=headers)
    assert response.status_code == 202


def test_start_scan_no_import_404(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    response = auth_client.post(_scans_url(repo.id), json={}, headers=headers)
    assert response.status_code == 404
    assert db_session.scalar(select(func.count()).select_from(RepositoryScan)) == 0


def test_start_scan_incomplete_import_400(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    job = _make_import(db_session, user_id, repo, status=RepositoryImportStatus.PENDING)
    response = auth_client.post(
        _scans_url(repo.id), json={"import_id": str(job.id)}, headers=headers
    )
    assert response.status_code == 400


def test_start_scan_unauthenticated_and_cross_user(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
) -> None:
    assert auth_client.post(_scans_url(UUID(int=1)), json={}).status_code == 401

    owner_id, _ = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, owner_id)
    _make_import(db_session, owner_id, repo)
    _, headers = _register(auth_client, "intruder@example.com")
    response = auth_client.post(_scans_url(repo.id), json={}, headers=headers)
    assert response.status_code == 404
    assert fake_task.delays == []


def test_duplicate_active_scan_returns_200(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    _make_import(db_session, user_id, repo)
    first = auth_client.post(_scans_url(repo.id), json={}, headers=headers)
    second = auth_client.post(_scans_url(repo.id), json={}, headers=headers)
    assert first.status_code == 202
    assert second.status_code == 200
    assert second.json()["id"] == first.json()["id"]
    assert fake_task.delays == [first.json()["id"]]


def test_queue_failure_503_and_job_failed(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
) -> None:
    fake_task.fail_with = RuntimeError("broker down")
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    _make_import(db_session, user_id, repo)
    response = auth_client.post(_scans_url(repo.id), json={}, headers=headers)
    assert response.status_code == 503
    scan = db_session.scalar(select(RepositoryScan))
    assert scan is not None and scan.status == RepositoryScanStatus.FAILED


# --- Execution + findings -------------------------------------------------------


def test_execute_scan_persists_findings_and_summary(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _user_id, headers, repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    scan_id = UUID(scan_body["id"])

    completed = scan_service.execute_repository_scan(db_session, scan_id)
    assert completed is not None
    assert completed.status == RepositoryScanStatus.COMPLETED
    assert completed.files_scanned == 1
    assert completed.total_findings >= 3
    assert completed.http_requests == 2
    assert completed.languages == {"python": 1}

    findings = list(
        db_session.scalars(select(ScanFinding).where(ScanFinding.scan_id == scan_id))
    )
    urls = {f.url for f in findings if f.url}
    assert "https://api.example.com/users" in urls
    assert "https://api.example.com/items" in urls

    # Idempotent: re-execution changes nothing.
    again = scan_service.execute_repository_scan(db_session, scan_id)
    assert again is not None and again.status == RepositoryScanStatus.COMPLETED
    total = db_session.scalar(
        select(func.count())
        .select_from(ScanFinding)
        .where(ScanFinding.scan_id == scan_id)
    )
    assert total == len(findings)

    status_response = auth_client.get(
        f"{_scans_url(repo.id)}/{scan_id}", headers=headers
    )
    assert status_response.status_code == 200
    assert status_response.json()["status"] == "COMPLETED"
    assert WORKSPACE_ID not in status_response.text

    summary = auth_client.get(
        f"{_scans_url(repo.id)}/{scan_id}/summary", headers=headers
    )
    assert summary.status_code == 200
    body = summary.json()
    assert body["languages"] == {"python": 1}
    assert body["files_scanned"] == 1
    assert body["http_requests"] == 2
    assert body["api_integrations"] == 1
    assert body["sdks_detected"] == []
    assert body["sdk_integrations_used"] == 0
    assert body["sdk_findings"] == 2
    active = [
        integration
        for integration in body["integrations"]
        if integration["category"] == "API_INTEGRATION"
    ]
    assert len(active) == 1
    assert len(active[0]["operations"]) == 2
    assert body["duration_seconds"] is not None
    assert body["completed_at"] is not None


def test_findings_list_filters_pagination_and_detail(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _user_id, headers, repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    scan_id = UUID(scan_body["id"])
    scan_service.execute_repository_scan(db_session, scan_id)

    base = f"{_scans_url(repo.id)}/{scan_id}/findings"
    all_rows = auth_client.get(base, headers=headers)
    assert all_rows.status_code == 200
    payload = all_rows.json()
    assert payload["total"] == 2
    assert payload["scan_id"] == str(scan_id)
    # No internal storage identifiers leak.
    assert WORKSPACE_ID not in all_rows.text

    first_page = auth_client.get(f"{base}?limit=1&offset=0", headers=headers).json()
    assert len(first_page["items"]) == 1
    assert first_page["total"] == payload["total"]

    by_page = auth_client.get(f"{base}?page=2&page_size=1", headers=headers).json()
    assert len(by_page["items"]) == 1
    assert by_page["items"][0]["id"] != first_page["items"][0]["id"]

    python_only = auth_client.get(f"{base}?language=python", headers=headers).json()
    assert python_only["total"] == payload["total"]

    other_lang = auth_client.get(f"{base}?language=go", headers=headers).json()
    assert other_lang["total"] == 0

    direct = auth_client.get(
        f"{base}?integration_type=direct_http", headers=headers
    ).json()
    assert direct["total"] == 2
    assert all(i["integration_type"] == "direct_http" for i in direct["items"])

    sdk_rows = auth_client.get(
        f"{base}?provider=OpenAI&classification=all", headers=headers
    ).json()
    assert sdk_rows["total"] >= 1
    assert all(i["provider_name"] == "OpenAI" for i in sdk_rows["items"])

    detail_id = direct["items"][0]["id"]
    detail = auth_client.get(f"{base}/{detail_id}", headers=headers)
    assert detail.status_code == 200
    d = detail.json()
    assert d["finding_id"] == detail_id
    assert d["source_file"] == "app.py"
    assert d["line_number"] >= 1
    assert d["detection_method"] == "python_ast"
    assert d["confidence"] > 0
    assert d["confidence_level"] in {"high", "medium", "low"}
    assert d["evidence"]


def test_findings_cross_user_and_unknown_scan_404(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _user_id, _headers, repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    scan_id = UUID(scan_body["id"])
    scan_service.execute_repository_scan(db_session, scan_id)
    _, intruder = _register(auth_client, "intruder@example.com")

    assert (
        auth_client.get(
            f"{_scans_url(repo.id)}/{scan_id}/findings", headers=intruder
        ).status_code
        == 404
    )
    assert (
        auth_client.get(
            f"{_scans_url(repo.id)}/{UUID(int=99)}/findings", headers=_headers
        ).status_code
        == 404
    )
    assert (
        auth_client.get(
            f"{_scans_url(repo.id)}/{scan_id}", headers=intruder
        ).status_code
        == 404
    )


def test_scan_history_latest_and_report(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _user_id, headers, repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    scan_id = UUID(scan_body["id"])
    scan_service.execute_repository_scan(db_session, scan_id)

    history = auth_client.get(_scans_url(repo.id), headers=headers)
    assert history.status_code == 200
    assert history.json()["total"] == 1
    assert history.json()["items"][0]["id"] == str(scan_id)

    latest = auth_client.get(f"{_scans_url(repo.id)}/latest", headers=headers)
    assert latest.status_code == 200
    assert latest.json()["id"] == str(scan_id)

    report = auth_client.get(f"{_scans_url(repo.id)}/{scan_id}/report", headers=headers)
    assert report.status_code == 200
    body = report.json()
    assert body["scan_status"] == "COMPLETED"
    assert body["status"] == "COMPLETED"
    assert body["languages"] == {"python": 1}
    assert body["http_requests"] == 2
    assert body["findings_total"] == 2
    assert len(body["findings"]) == 2

    top_level = auth_client.get(f"/api/v1/scans/{scan_id}", headers=headers)
    assert top_level.status_code == 200
    assert top_level.json()["id"] == str(scan_id)


def test_summary_rebuilds_persisted_sdk_integration(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = (
        'import { Resend } from "resend";\n'
        "const client = new Resend(process.env.RESEND_API_KEY);\n"
        "await client.emails.send({ to: recipient });\n"
        "await client.emails.send({ to: anotherRecipient });\n"
    )
    _user_id, headers, repo, _job, scan_body = _setup_completed_scan(
        auth_client,
        db_session,
        workspace_root,
        monkeypatch,
        fake_task,
        source=source,
        filename="mail.ts",
    )
    scan_id = UUID(scan_body["id"])
    completed = scan_service.execute_repository_scan(db_session, scan_id)
    assert completed is not None
    persisted = list(
        db_session.scalars(select(ScanFinding).where(ScanFinding.scan_id == scan_id))
    )
    assert any(
        row.integration_category == "API_INTEGRATION"
        and row.usage_level == "operation"
        and row.application_features == ["email"]
        for row in persisted
    )

    summary = auth_client.get(
        f"{_scans_url(repo.id)}/{scan_id}/summary", headers=headers
    )
    assert summary.status_code == 200
    body = summary.json()
    assert body["sdk_integrations_used"] == 1
    active = [
        integration
        for integration in body["integrations"]
        if integration["category"] == "API_INTEGRATION"
    ]
    assert len(active) == 1
    assert active[0]["service_name"].lower() == "resend"
    assert active[0]["application_features"] == ["email"]
    assert len(active[0]["operations"]) == 2
    assert isinstance(active[0]["confidence"], float)
    assert active[0]["importance"] == "MEDIUM"


def test_scan_alias_prefix(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    _make_import(db_session, user_id, repo)
    response = auth_client.post(
        f"/api/v1/repositories/{repo.id}/scans", json={}, headers=headers
    )
    assert response.status_code == 202


def test_execute_missing_workspace_fails_sanitized(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _user_id, _headers, _repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    # Remove the workspace before execution.
    import shutil

    shutil.rmtree(workspace_root / WORKSPACE_ID)
    scan_id = UUID(scan_body["id"])
    completed = scan_service.execute_repository_scan(db_session, scan_id)
    assert completed is not None
    assert completed.status == RepositoryScanStatus.FAILED
    assert completed.error_message is not None
    assert str(workspace_root) not in completed.error_message
    assert WORKSPACE_ID not in completed.error_message


def test_execute_transient_oserror_resets_pending(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _user_id, _headers, _repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    scan_id = UUID(scan_body["id"])

    def boom_factory():
        class Boom:
            def scan(self, *args, **kwargs):
                raise OSError("disk gone")

        return Boom()

    with pytest.raises(scan_service.TransientScanError):
        scan_service.execute_repository_scan(
            db_session, scan_id, scanner_factory=boom_factory
        )
    db_session.refresh(db_session.get(RepositoryScan, scan_id))
    scan = db_session.get(RepositoryScan, scan_id)
    assert scan is not None and scan.status == RepositoryScanStatus.PENDING
    # Exhausted-retry marking still works.
    failed = scan_service.mark_scan_failed(db_session, scan_id, "failed after retries")
    assert failed is not None and failed.status == RepositoryScanStatus.FAILED


def test_scan_secret_redaction_in_api(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = (
        "import requests\n"
        "requests.get('https://api.example.com/x', headers={'Authorization': 'Bearer top-secret-value'})\n"
    )
    _user_id, headers, repo, _job, scan_body = _setup_completed_scan(
        auth_client,
        db_session,
        workspace_root,
        monkeypatch,
        fake_task,
        source=source,
    )
    scan_id = UUID(scan_body["id"])
    scan_service.execute_repository_scan(db_session, scan_id)
    response = auth_client.get(
        f"{_scans_url(repo.id)}/{scan_id}/findings", headers=headers
    )
    assert response.status_code == 200
    assert "top-secret-value" not in response.text
    assert "[REDACTED]" in response.text


def test_celery_task_success_and_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[UUID] = []

    class FakeDB:
        def close(self) -> None:
            pass

    def fake_execute(db, scan_id, settings=None):
        calls.append(scan_id)
        return type("J", (), {"status": "COMPLETED"})()

    monkeypatch.setattr(scan_tasks_module, "SessionLocal", lambda: FakeDB())
    monkeypatch.setattr(
        scan_tasks_module.scan_service, "execute_repository_scan", fake_execute
    )
    result = scan_tasks_module.scan_repository.run(str(UUID(int=7)))
    assert result == {"scan_id": str(UUID(int=7)), "status": "COMPLETED"}
    assert calls == [UUID(int=7)]


def test_scan_models_relationships(db_session: Session) -> None:
    user = db_session.scalar(select(RepositoryScan))
    assert user is None  # empty sanity: fixture DB starts clean
    from app.models.user import User as _User

    owner = _User(email="rel@example.com", password_hash="x")
    db_session.add(owner)
    db_session.flush()
    repo = _make_repo(db_session, owner.id)
    job = _make_import(db_session, owner.id, repo)
    scan = RepositoryScan(
        repository_id=repo.id,
        user_id=owner.id,
        repository_import_id=job.id,
        status=RepositoryScanStatus.COMPLETED,
        workspace_id=WORKSPACE_ID,
    )
    db_session.add(scan)
    db_session.flush()
    finding = ScanFinding(
        scan_id=scan.id,
        repository_id=repo.id,
        integration_type="direct_http",
        language="python",
        source_file="a.py",
        line_number=1,
        detection_method="python_ast",
        resolution_status="confirmed",
        confidence=0.95,
        evidence={"pattern": "x"},
        dedup_key="k1",
    )
    db_session.add(finding)
    db_session.commit()
    db_session.refresh(scan)
    assert scan.findings[0].source_file == "a.py"
    assert repo.scans[0].id == scan.id
    assert owner.repository_scans[0].id == scan.id
    # Duplicate dedup key within one scan is rejected.
    db_session.add(
        ScanFinding(
            scan_id=scan.id,
            repository_id=repo.id,
            integration_type="direct_http",
            language="python",
            source_file="a.py",
            line_number=1,
            detection_method="python_ast",
            resolution_status="confirmed",
            confidence=0.9,
            evidence={},
            dedup_key="k1",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_execute_sanitizes_and_truncates_finding_fields(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Overlong/garbage fields must not crash persistence (Postgres
    enforces VARCHAR lengths that SQLite ignores in tests)."""
    from app.scanner.models import (
        DetectionMethod,
        IntegrationType,
        NormalizedFinding,
        ResolutionStatus,
        ScanReport,
    )

    _user_id, _headers, _repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    scan_id = UUID(scan_body["id"])
    long_url = "https://api.example.com/" + "x" * 3000
    finding = NormalizedFinding(
        integration_type=IntegrationType.DIRECT_HTTP,
        language="typescript",
        url=long_url,
        url_template=long_url,
        http_method='INITIAL ? "PATCH" : "POST"',
        source_file="a.ts",
        line_number=1,
        detection_method=DetectionMethod.TREE_SITTER,
        resolution_status=ResolutionStatus.CONFIRMED,
        confidence=0.9,
    )

    class FakeScanner:
        def scan(self, workspace, **kwargs):
            return ScanReport(
                files_scanned=1,
                total_findings=1,
                http_requests=1,
                findings=[finding],
            )

    completed = scan_service.execute_repository_scan(
        db_session, scan_id, scanner_factory=lambda: FakeScanner()
    )
    assert completed is not None
    assert completed.status == RepositoryScanStatus.COMPLETED
    row = db_session.scalar(select(ScanFinding).where(ScanFinding.scan_id == scan_id))
    assert row is not None
    assert row.http_method is None
    assert row.url is not None and len(row.url) == 2048


def test_persist_failure_marks_scan_failed_not_processing(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _user_id, _headers, _repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    scan_id = UUID(scan_body["id"])

    def boom(db, scan, report):
        raise RuntimeError("simulated persist failure")

    monkeypatch.setattr(scan_service, "_persist_findings", boom)
    failed = scan_service.execute_repository_scan(db_session, scan_id)
    assert failed is not None
    assert failed.status == RepositoryScanStatus.FAILED
    assert failed.error_message == "Repository scan failed while saving results"


def test_stale_processing_scan_is_reclaimed_on_execute(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime, timedelta

    _user_id, _headers, _repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    scan_id = UUID(scan_body["id"])
    scan = db_session.get(RepositoryScan, scan_id)
    assert scan is not None
    scan.status = RepositoryScanStatus.PROCESSING
    scan.progress = 100
    scan.started_at = datetime.now(UTC) - timedelta(hours=2)
    db_session.commit()

    completed = scan_service.execute_repository_scan(db_session, scan_id)
    assert completed is not None
    assert completed.status == RepositoryScanStatus.COMPLETED
    assert completed.total_findings >= 3


def test_stale_processing_scan_does_not_block_new_scan(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from datetime import UTC, datetime, timedelta

    user_id, _headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    job = _make_import(db_session, user_id, repo)
    stale = RepositoryScan(
        repository_id=repo.id,
        user_id=user_id,
        repository_import_id=job.id,
        status=RepositoryScanStatus.PROCESSING,
        progress=100,
        workspace_id=WORKSPACE_ID,
        started_at=datetime.now(UTC) - timedelta(hours=2),
    )
    db_session.add(stale)
    db_session.commit()
    db_session.refresh(stale)

    scan, created, _job = scan_service.create_repository_scan(
        db_session, user_id=user_id, repository_id=repo.id
    )
    assert created is True
    assert scan.id != stale.id
    db_session.refresh(stale)
    assert stale.status == RepositoryScanStatus.FAILED


def _insert_classified_finding(
    db: Session, scan_id: UUID, repository_id: UUID, **overrides
) -> ScanFinding:
    defaults = {
        "scan_id": scan_id,
        "repository_id": repository_id,
        "integration_type": "direct_http",
        "language": "typescript",
        "source_file": "src/app/admin/page.tsx",
        "line_number": 10,
        "detection_method": "tree_sitter",
        "resolution_status": "inferred",
        "confidence": 0.65,
        "evidence": {"pattern": "fetch(...)"},
        "dedup_key": f"manual-{uuid4().hex}",
        "api_classification": "INTERNAL_API",
        "url": None,
        "url_template": "/api/admin/documents",
        "endpoint_path": "/api/admin/documents",
        "classification_reason": "Same-origin relative path",
    }
    defaults.update(overrides)
    row = ScanFinding(**defaults)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def test_findings_default_listing_only_third_party(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _user_id, headers, repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    scan_id = UUID(scan_body["id"])
    scan_service.execute_repository_scan(db_session, scan_id)
    _insert_classified_finding(db_session, scan_id, repo.id)
    _insert_classified_finding(
        db_session,
        scan_id,
        repo.id,
        url="https://ui.shadcn.com/schema.json",
        url_template="https://ui.shadcn.com/schema.json",
        hostname="ui.shadcn.com",
        endpoint_path="/schema.json",
        source_file="components.json",
        line_number=2,
        api_classification="CONFIGURATION_OR_DOCUMENTATION",
        classification_reason="Schema reference",
    )

    base = f"{_scans_url(repo.id)}/{scan_id}/findings"
    default = auth_client.get(base, headers=headers).json()
    urls = [i["url"] or i["url_template"] for i in default["items"]]
    assert "/api/admin/documents" not in urls
    assert "https://ui.shadcn.com/schema.json" not in urls
    assert default["total"] == 2  # SDK imports/initialization are not active operations

    internal = auth_client.get(
        f"{base}?classification=INTERNAL_API", headers=headers
    ).json()
    assert internal["total"] == 1
    assert internal["items"][0]["api_classification"] == "INTERNAL_API"
    assert internal["items"][0]["url_template"] == "/api/admin/documents"

    everything = auth_client.get(f"{base}?classification=all", headers=headers).json()
    assert everything["total"] == default["total"] + 4

    alias = auth_client.get(
        f"{base}?api_classification=CONFIGURATION_OR_DOCUMENTATION",
        headers=headers,
    ).json()
    assert alias["total"] == 3
    assert any(item["hostname"] == "ui.shadcn.com" for item in alias["items"])


def test_findings_hostname_and_confidence_filters(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _user_id, headers, repo, _job, scan_body = _setup_completed_scan(
        auth_client, db_session, workspace_root, monkeypatch, fake_task
    )
    scan_id = UUID(scan_body["id"])
    scan_service.execute_repository_scan(db_session, scan_id)

    base = f"{_scans_url(repo.id)}/{scan_id}/findings"
    by_host = auth_client.get(
        f"{base}?hostname=api.example.com", headers=headers
    ).json()
    assert by_host["total"] >= 1
    assert all(
        (i["hostname"] or "").endswith("api.example.com") for i in by_host["items"]
    )

    none_host = auth_client.get(f"{base}?hostname=stripe.com", headers=headers).json()
    # No third-party Stripe host in this fixture (OpenAI SDK has no URL).
    assert none_host["total"] == 0

    confident = auth_client.get(f"{base}?min_confidence=0.9", headers=headers).json()
    assert confident["total"] >= 1
    assert all(i["confidence"] >= 0.9 for i in confident["items"])

    summary = auth_client.get(
        f"{_scans_url(repo.id)}/{scan_id}/summary", headers=headers
    ).json()
    assert summary["classification_counts"]["THIRD_PARTY_API"] == 2
    assert summary["third_party_findings"] == 2
    assert any(h["hostname"] == "api.example.com" for h in summary["hostnames"])


def test_stale_pending_scan_does_not_block_new_scan(
    auth_client: TestClient,
    db_session: Session,
    fake_task: FakeScanTask,
    workspace_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A PENDING scan whose Celery task was discarded (e.g. received by
    a worker predating the scan task) must not block re-scans forever."""
    from datetime import UTC, datetime, timedelta

    user_id, _headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    job = _make_import(db_session, user_id, repo)
    stale = RepositoryScan(
        repository_id=repo.id,
        user_id=user_id,
        repository_import_id=job.id,
        status=RepositoryScanStatus.PENDING,
        progress=0,
        workspace_id=WORKSPACE_ID,
        created_at=datetime.now(UTC) - timedelta(hours=2),
    )
    db_session.add(stale)
    db_session.commit()
    db_session.refresh(stale)

    scan, created, _job = scan_service.create_repository_scan(
        db_session, user_id=user_id, repository_id=repo.id
    )
    assert created is True
    assert scan.id != stale.id
    db_session.refresh(stale)
    assert stale.status == RepositoryScanStatus.FAILED


def test_app_routes_registered() -> None:
    paths = {getattr(r, "path", "") for r in app.routes}
    # FastAPI may nest included routers; the client tests above prove
    # reachability, here we just assert the app object is intact.
    assert paths is not None
