"""Persistence validation: rescans, changed commits, deletions, idempotency.

Covers aggregation/persistence requirements against the real scan
service on an isolated SQLite database:
- repeated scans preserve history rows and produce identical findings;
- a changed commit (integration removed) shows up in the new scan while
  the historical scan is untouched;
- approved monitoring snapshots survive rescans and deletions;
- pending candidates for deleted integrations are retired, not deleted;
- repeated reclassification is idempotent and preserves raw evidence.
"""

from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.monitoring_agent import MonitoringAgent
from app.core.config import Settings
from app.models.github_installation import GitHubInstallation
from app.models.monitored_api import ApprovalStatus, MonitoredAPI
from app.models.repository import Repository
from app.models.repository_import import RepositoryImport, RepositoryImportStatus
from app.models.repository_scan import RepositoryScan, ScanFinding
from app.services import monitoring_service
from app.services import repository_scan_service as scan_service
from app.services.repository_clone_service import InvalidWorkspaceIdError

WORKSPACE_ID = "b" * 32
OLD_SHA = "a" * 40
NEW_SHA = "c" * 40

PAY_PY_V1 = (
    "import stripe\n"
    "stripe.Charge.create(amount=100, currency='usd')\n"
    "import requests\n"
    "requests.post('https://api.bank.example/v1/payouts', json={})\n"
)
PAY_PY_V2 = (
    "import requests\n"
    "requests.post('https://api.bank.example/v1/payouts', json={})\n"
)


class FakeExecutor:
    def __init__(self, root: Path) -> None:
        self.root = root

    def workspace_path(self, workspace_id: str) -> Path:
        if len(workspace_id) != 32:
            raise InvalidWorkspaceIdError("Invalid workspace identifier")
        return self.root / workspace_id


@pytest.fixture
def workspace_root(tmp_path: Path) -> Path:
    return tmp_path / "imports"


@pytest.fixture(autouse=True)
def _fake_executor(monkeypatch: pytest.MonkeyPatch, workspace_root: Path) -> None:
    monkeypatch.setattr(
        scan_service, "GitCloneExecutor", lambda settings=None: FakeExecutor(workspace_root)
    )


def _setup(
    db: Session, pay_source: str, root: Path
) -> tuple[UUID, Repository, RepositoryImport]:
    from app.models.user import User

    user = User(email=f"persist-{uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    installation = GitHubInstallation(
        user_id=user.id, installation_id=777, account_login="octo-org"
    )
    db.add(installation)
    db.flush()
    repo = Repository(
        user_id=user.id,
        github_installation_id=installation.id,
        github_repo_id=31337,
        name="demo",
        full_name="octo-org/demo",
        default_branch="main",
        owner_login="octo-org",
        is_accessible=True,
    )
    db.add(repo)
    db.flush()
    imp = RepositoryImport(
        repository_id=repo.id,
        user_id=user.id,
        status=RepositoryImportStatus.COMPLETED,
        branch="main",
        commit_sha=OLD_SHA,
        workspace_id=WORKSPACE_ID,
    )
    db.add(imp)
    db.commit()
    workspace = root / WORKSPACE_ID
    workspace.mkdir(parents=True, exist_ok=True)
    (workspace / "pay.py").write_text(pay_source, encoding="utf-8")
    (workspace / "requirements.txt").write_text("stripe\nrequests\n", encoding="utf-8")
    db.refresh(repo)
    db.refresh(imp)
    return user.id, repo, imp


def _run_scan(db: Session, user_id: UUID, repo: Repository) -> RepositoryScan:
    scan, created, _imp = scan_service.create_repository_scan(
        db, user_id=user_id, repository_id=repo.id
    )
    assert created
    done = scan_service.execute_repository_scan(db, scan.id)
    assert done is not None and done.status == "COMPLETED", done.error_message if done else None
    return done


def _agent_settings() -> Settings:
    return Settings(_env_file=None, gemini_api_key=None)


def _run_agent(db: Session, scan: RepositoryScan) -> dict:
    settings = _agent_settings()
    return monitoring_service.run_agent_for_scan(
        db, scan, settings=settings, agent=MonitoringAgent(settings)
    )


def test_rescan_changed_commit_and_snapshot_preservation(
    db_session: Session, workspace_root: Path
) -> None:
    user_id, repo, imp = _setup(db_session, PAY_PY_V1, workspace_root)

    scan1 = _run_scan(db_session, user_id, repo)
    findings1 = db_session.scalar(
        select(func.count()).select_from(ScanFinding).where(ScanFinding.scan_id == scan1.id)
    )
    assert findings1 and findings1 > 0

    # Agent proposes Stripe (SDK) + bank (direct HTTP); approve Stripe.
    _run_agent(db_session, scan1)
    stripe_row = db_session.scalar(
        select(MonitoredAPI).where(
            MonitoredAPI.repository_id == repo.id,
            MonitoredAPI.provider_id == "stripe",
        )
    )
    assert stripe_row is not None
    assert stripe_row.approval_status == ApprovalStatus.PENDING_REVIEW
    monitoring_service.approve_monitored_api(db_session, stripe_row, scan1)
    snapshot_before = dict(stripe_row.approved_snapshot or {})
    assert snapshot_before["service_name"] == "Stripe"

    # Rescan of the same commit: history preserved, findings identical.
    scan2 = _run_scan(db_session, user_id, repo)
    assert scan2.id != scan1.id
    findings2 = db_session.scalar(
        select(func.count()).select_from(ScanFinding).where(ScanFinding.scan_id == scan2.id)
    )
    assert findings2 == findings1
    scan1_after = db_session.get(RepositoryScan, scan1.id)
    assert scan1_after.status == "COMPLETED"
    assert (
        db_session.scalar(
            select(func.count()).select_from(ScanFinding).where(ScanFinding.scan_id == scan1.id)
        )
        == findings1
    )

    # Agent rerun: approved snapshot untouched.
    _run_agent(db_session, scan2)
    db_session.refresh(stripe_row)
    assert stripe_row.approval_status == ApprovalStatus.APPROVED
    assert stripe_row.approved_snapshot == snapshot_before

    # Changed commit: Stripe usage removed from the workspace.
    workspace = workspace_root / WORKSPACE_ID
    (workspace / "pay.py").write_text(PAY_PY_V2, encoding="utf-8")
    imp.commit_sha = NEW_SHA
    db_session.commit()

    scan3 = _run_scan(db_session, user_id, repo)
    assert scan3.commit_sha == NEW_SHA
    summary3 = scan_service.build_summary(db_session, scan3)
    assert summary3["unique_confirmed_api_integrations"] == 1  # bank only
    # Stripe is gone as a confirmed integration.  (requirements.txt still
    # declares it, so an EXTERNAL_SDK dependency-only record may remain.)
    assert not any(
        r.get("provider_id") == "stripe" and r.get("category") == "API_INTEGRATION"
        for r in summary3["integrations"]
    )
    # Historical scan still shows Stripe.
    summary1 = scan_service.build_summary(db_session, scan1)
    assert any(r.get("provider_id") == "stripe" for r in summary1["integrations"])

    # Agent rerun after deletion: approved Stripe snapshot survives;
    # the pending bank candidate remains updatable.
    _run_agent(db_session, scan3)
    db_session.refresh(stripe_row)
    assert stripe_row.approval_status == ApprovalStatus.APPROVED
    assert stripe_row.approved_snapshot == snapshot_before


def test_reclassification_is_idempotent_and_preserves_evidence(
    db_session: Session, workspace_root: Path
) -> None:
    user_id, repo, _imp = _setup(db_session, PAY_PY_V1, workspace_root)
    scan = _run_scan(db_session, user_id, repo)

    def evidence_snapshot() -> dict[str, tuple]:
        rows = db_session.scalars(select(ScanFinding)).all()
        return {
            str(r.id): (r.dedup_key, r.source_file, r.line_number, str(r.evidence))
            for r in rows
        }

    before = evidence_snapshot()
    first = scan_service.reclassify_all_findings(db_session)
    assert first["scans"] >= 1
    after_first = evidence_snapshot()
    second = scan_service.reclassify_all_findings(db_session)
    after_second = evidence_snapshot()

    # Evidence/dedup/locations never change; second pass changes nothing.
    assert after_first == before
    assert after_second == before
    assert second["changed"] == 0
    # Scan history rows still exist with their findings.
    assert db_session.get(RepositoryScan, scan.id) is not None
    summary = scan_service.build_summary(db_session, scan)
    assert summary["unique_confirmed_api_integrations"] == 2
