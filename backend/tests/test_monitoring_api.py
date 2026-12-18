"""Monitoring API + approve/snapshot flow end-to-end (SQLite, fake tasks)."""

from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

import app.api.v1.monitoring as monitoring_module
from app.agent.monitoring_agent import MonitoringAgent
from app.core.config import Settings
from app.models.github_installation import GitHubInstallation
from app.models.monitored_api import ApiChangeEvent, MonitoredAPI
from app.models.repository import Repository
from app.models.repository_scan import RepositoryScan, RepositoryScanStatus, ScanFinding
from app.services import monitoring_service

PASSWORD = "supersecret-password"


class FakeTask:
    def __init__(self) -> None:
        self.args: list[str] = []

    def delay(self, arg: str) -> object:
        self.args.append(arg)
        return type("R", (), {"id": "fake-celery"})()


@pytest.fixture
def fake_tasks(monkeypatch: pytest.MonkeyPatch) -> dict[str, FakeTask]:
    fakes = {
        "analysis": FakeTask(),
        "check": FakeTask(),
        "pr": FakeTask(),
    }
    monkeypatch.setattr(monitoring_module, "run_monitoring_analysis", fakes["analysis"])
    monkeypatch.setattr(monitoring_module, "check_monitored_api_task", fakes["check"])
    monkeypatch.setattr(
        monitoring_module, "create_pull_request_for_change", fakes["pr"]
    )
    return fakes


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


def _make_completed_scan(db: Session, user_id: UUID, repo: Repository) -> RepositoryScan:
    scan = RepositoryScan(
        repository_id=repo.id,
        user_id=user_id,
        status=RepositoryScanStatus.COMPLETED,
        progress=100,
        commit_sha="a" * 40,
        total_findings=2,
    )
    db.add(scan)
    db.flush()
    db.add(
        ScanFinding(
            scan_id=scan.id,
            repository_id=repo.id,
            integration_type="sdk",
            provider_name="Stripe",
            language="python",
            sdk_name="Stripe",
            sdk_package="stripe",
            url="https://api.stripe.com/v1/charges",
            url_template="https://api.stripe.com/v1/charges",
            source_file="src/pay.py",
            line_number=12,
            detection_method="sdk_analysis",
            resolution_status="confirmed",
            api_classification="THIRD_PARTY_API",
            confidence=0.9,
            evidence={
                "operation": "charges.create",
                "sdk_usage_level": "operation",
                "pattern": "stripe.Charge.create(amount=100)",
            },
            dedup_key="stripe-sdk-operation",
        )
    )
    db.add(
        ScanFinding(
            scan_id=scan.id,
            repository_id=repo.id,
            integration_type="configuration",
            language="text",
            url="https://media.example.net/banner.webp",
            source_file="src/index.html",
            line_number=3,
            detection_method="url_extraction",
            resolution_status="inferred",
            api_classification="CONFIGURATION_OR_DOCUMENTATION",
            confidence=0.6,
            evidence={"pattern": '<img src="https://media.example.net/banner.webp">'},
            dedup_key="asset-banner",
        )
    )
    db.commit()
    db.refresh(scan)
    return scan


def test_agent_approve_snapshot_sources_and_summary(
    auth_client: TestClient,
    db_session: Session,
    fake_tasks: dict[str, FakeTask],
) -> None:
    user_id, headers = _register(auth_client, "owner@example.com")
    repo = _make_repo(db_session, user_id)
    scan = _make_completed_scan(db_session, user_id, repo)

    # Agent run (deterministic: no Gemini key in this Settings).
    settings = Settings(_env_file=None, gemini_api_key=None)
    agent = MonitoringAgent(settings)
    result = monitoring_service.run_agent_for_scan(
        db_session, scan, settings=settings, agent=agent
    )
    assert result["candidates"] == 1
    assert result["excluded_count"] >= 1  # the asset finding is excluded

    row = db_session.query(MonitoredAPI).one()
    assert row.service_name == "Stripe"
    assert row.agent_verdict == "MONITOR"
    assert row.approval_status == "PENDING_REVIEW"
    assert row.sources  # Stripe docs source seeded

    base = f"/api/v1/github/repositories/{repo.id}"
    listing = auth_client.get(f"{base}/monitored-apis", headers=headers)
    assert listing.status_code == 200
    assert listing.json()["total"] == 1
    assert listing.json()["items"][0]["service_name"] == "Stripe"

    # Bulk approve -> snapshot frozen, monitoring active.
    approved = auth_client.post(
        f"{base}/monitored-apis/approve",
        json={"ids": [str(row.id)]},
        headers=headers,
    )
    assert approved.status_code == 200
    body = approved.json()
    assert body["approved_count"] == 1
    item = body["approved"][0]
    assert item["approval_status"] == "APPROVED"
    assert item["monitoring_status"] == "ACTIVE"
    assert item["approved_snapshot"]["service_name"] == "Stripe"
    assert item["approved_snapshot"]["operations"]

    # Re-running the agent (new scan data) must not clobber the snapshot.
    monitoring_service.run_agent_for_scan(db_session, scan, settings=settings, agent=agent)
    db_session.refresh(row)
    assert row.approved_snapshot["service_name"] == "Stripe"
    assert row.approval_status == "APPROVED"

    # Sources CRUD.
    created = auth_client.post(
        f"{base}/monitored-apis/{row.id}/sources",
        json={"source_type": "openapi", "source_url": "https://api.stripe.com/openapi.json"},
        headers=headers,
    )
    assert created.status_code == 201
    source_id = created.json()["id"]
    patched = auth_client.patch(
        f"{base}/monitored-apis/{row.id}/sources/{source_id}",
        json={"is_active": False},
        headers=headers,
    )
    assert patched.status_code == 200
    assert patched.json()["is_active"] is False
    deleted = auth_client.delete(
        f"{base}/monitored-apis/{row.id}/sources/{source_id}", headers=headers
    )
    assert deleted.status_code == 204

    # Check-now queues the Celery task.
    check = auth_client.post(f"{base}/monitored-apis/{row.id}/check", headers=headers)
    assert check.status_code == 202
    assert fake_tasks["check"].args == [str(row.id)]

    # A detected breaking change -> create-pr queues its task.
    event = ApiChangeEvent(
        monitored_api_id=row.id,
        repository_id=repo.id,
        user_id=user_id,
        change_type="OPENAPI_CHANGED",
        severity="BREAKING",
        summary="Stripe API contract changed (1 breaking)",
        details=[{"kind": "endpoint_removed", "breaking": True, "detail": "Endpoint /v1/legacy was removed"}],
        status="NEW",
    )
    db_session.add(event)
    db_session.commit()
    pr = auth_client.post(
        f"{base}/api-changes/{event.id}/create-pr", headers=headers
    )
    assert pr.status_code == 202
    assert fake_tasks["pr"].args == [str(event.id)]

    changes = auth_client.get(f"{base}/api-changes", headers=headers)
    assert changes.status_code == 200
    assert changes.json()["total"] == 1
    assert changes.json()["items"][0]["service_name"] == "Stripe"

    # Cross-repository summary.
    summary = auth_client.get("/api/v1/monitoring/summary", headers=headers)
    assert summary.status_code == 200
    data = summary.json()
    assert data["monitoring"] == 1
    assert data["breaking_changes"] == 1
    # Reflects GEMINI_API_KEY in the local .env (present on dev machines).
    assert isinstance(data["agent_llm_enabled"], bool)

    # Agent-analysis endpoint queues a re-run for the completed scan.
    started = auth_client.post(
        f"{base}/scans/{scan.id}/agent-analysis", headers=headers
    )
    assert started.status_code == 202
    assert fake_tasks["analysis"].args == [str(scan.id)]


def test_monitoring_routes_enforce_ownership(
    auth_client: TestClient, db_session: Session, fake_tasks: dict[str, FakeTask]
) -> None:
    owner_id, owner_headers = _register(auth_client, "owner2@example.com")
    _, other_headers = _register(auth_client, "other@example.com")
    repo = _make_repo(db_session, owner_id)
    _make_completed_scan(db_session, owner_id, repo)

    missing = auth_client.get(
        f"/api/v1/github/repositories/{repo.id}/monitored-apis",
        headers=other_headers,
    )
    assert missing.status_code == 404

    # Unauthenticated is rejected.
    assert auth_client.get(f"/api/v1/github/repositories/{repo.id}/monitored-apis").status_code == 401
    assert owner_headers  # silence linters about the unused var pattern
