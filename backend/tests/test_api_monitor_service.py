"""API monitor checker tests: baseline, contract diff events, SSRF guard."""

import json
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.github_installation import GitHubInstallation
from app.models.monitored_api import ApiChangeEvent, MonitoredAPI, MonitorSource
from app.models.repository import Repository
from app.models.user import User
from app.services import api_monitor_service as monitor


def _settings() -> Settings:
    return Settings(_env_file=None, gemini_api_key=None)


def _make_api(db: Session) -> tuple[MonitoredAPI, MonitorSource]:
    user = User(email=f"monitor-{uuid4().hex[:8]}@example.com", password_hash="x")
    db.add(user)
    db.flush()
    installation = GitHubInstallation(
        user_id=user.id, installation_id=999, account_login="octo-org"
    )
    db.add(installation)
    db.flush()
    repo = Repository(
        user_id=user.id,
        github_installation_id=installation.id,
        github_repo_id=4242,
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
    )
    db.add(api)
    db.flush()
    source = MonitorSource(
        monitored_api_id=api.id,
        source_type="openapi",
        source_url="https://api.stripe.com/openapi.json",
    )
    db.add(source)
    db.commit()
    db.refresh(api)
    db.refresh(source)
    return api, source


_SPEC_V1 = {
    "openapi": "3.0.0",
    "info": {"title": "Stripe", "version": "1"},
    "paths": {"/v1/charges": {"post": {"responses": {"200": {}, "402": {}}}}},
}
_SPEC_V2 = {
    "openapi": "3.0.0",
    "info": {"title": "Stripe", "version": "2"},
    "paths": {"/v1/charges": {"post": {"responses": {"200": {}}}}},
}


def test_baseline_then_breaking_change_then_unchanged(db_session: Session) -> None:
    _api, source = _make_api(db_session)
    bodies = [json.dumps(_SPEC_V1).encode()]

    def fetcher(url: str, settings: Settings):
        return 200, bodies[-1]

    assert monitor.check_source(db_session, source, settings=_settings(), fetcher=fetcher) == "BASELINE_SET"
    assert db_session.scalars(select(ApiChangeEvent)).all() == []

    bodies.append(json.dumps(_SPEC_V2).encode())
    assert monitor.check_source(db_session, source, settings=_settings(), fetcher=fetcher) == "CHANGED"
    events = list(db_session.scalars(select(ApiChangeEvent)))
    assert len(events) == 1
    assert events[0].severity == "BREAKING"
    assert events[0].change_type == "OPENAPI_CHANGED"
    assert any(
        d["kind"] == "response_removed" and d["breaking"] for d in events[0].details
    )

    assert monitor.check_source(db_session, source, settings=_settings(), fetcher=fetcher) == "UNCHANGED"
    assert len(db_session.scalars(select(ApiChangeEvent)).all()) == 1


def test_docs_content_change_is_info_event(db_session: Session) -> None:
    _api, source = _make_api(db_session)
    source.source_type = "docs"
    source.source_url = "https://docs.stripe.com/api"
    db_session.commit()
    page = [b"<html><body>Charges API v1</body></html>"]

    def fetcher(url: str, settings: Settings):
        return 200, page[-1]

    assert monitor.check_source(db_session, source, settings=_settings(), fetcher=fetcher) == "BASELINE_SET"
    page.append(b"<html><body>Charges API v2 breaking news</body></html>")
    assert monitor.check_source(db_session, source, settings=_settings(), fetcher=fetcher) == "CHANGED"
    events = list(db_session.scalars(select(ApiChangeEvent)))
    assert len(events) == 1
    assert events[0].severity == "INFO"
    assert events[0].change_type == "CONTENT_CHANGED"


def test_fetch_errors_are_recorded_not_raised(db_session: Session) -> None:
    _api, source = _make_api(db_session)

    def not_found(url: str, settings: Settings):
        return 404, b"nope"

    assert monitor.check_source(db_session, source, settings=_settings(), fetcher=not_found) == "NOT_FOUND"

    def boom(url: str, settings: Settings):
        raise RuntimeError("network down")

    assert monitor.check_source(db_session, source, settings=_settings(), fetcher=boom) == "ERROR"
    db_session.refresh(source)
    assert source.last_status == "ERROR"
    assert "network down" in (source.last_error or "")


def test_ssrf_guard_rejects_internal_urls() -> None:
    assert monitor.validate_public_url("http://localhost/admin") is not None
    assert monitor.validate_public_url("http://127.0.0.1/x") is not None
    assert monitor.validate_public_url("http://10.0.0.5/x") is not None
    assert monitor.validate_public_url("http://service.internal/x") is not None
    assert monitor.validate_public_url("file:///etc/passwd") is not None
    # Public literal IP needs no DNS.
    assert monitor.validate_public_url("http://93.184.216.34/x") is None


def test_check_monitored_api_end_to_end(db_session: Session) -> None:
    api, _source = _make_api(db_session)

    def fetcher(url: str, settings: Settings):
        return 200, json.dumps(_SPEC_V1).encode()

    result = monitor.check_monitored_api(
        db_session, api, settings=_settings(), fetcher=fetcher, auto_create_pr=False
    )
    assert result["checked"] == 1
    assert result["events_created"] == 0
    db_session.refresh(api)
    assert api.last_checked_at is not None
