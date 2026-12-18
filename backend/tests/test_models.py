"""Model tests: metadata, constraints, relationships (SQLite-backed)."""

import uuid

import pytest
from sqlalchemy import Engine, UniqueConstraint, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

import app.models  # noqa: F401  (registers all models on Base.metadata)
from app.core.database import Base
from app.models import (
    APIIntegration,
    GitHubInstallation,
    MonitoringSource,
    Repository,
    User,
)

EXPECTED_TABLES = {
    "users",
    "github_installations",
    "github_install_states",
    "repositories",
    "api_integrations",
    "monitoring_sources",
    "repository_imports",
    "repository_scans",
    "scan_findings",
    "monitored_apis",
    "monitor_sources",
    "api_change_events",
    "pull_requests",
}

EXPECTED_UNIQUE_CONSTRAINTS = {
    "uq_github_installations_user_installation",
    "uq_repositories_installation_repo",
    "uq_api_integrations_repo_provider_type",
    "uq_monitoring_sources_integration_url",
    "uq_scan_findings_scan_dedup",
    "uq_monitored_apis_repo_integration_key",
    "uq_monitor_sources_api_url",
}

EXPECTED_FOREIGN_KEYS = {
    ("github_installations", "users.id"),
    ("github_install_states", "users.id"),
    ("repositories", "users.id"),
    ("repositories", "github_installations.id"),
    ("api_integrations", "repositories.id"),
    ("monitoring_sources", "api_integrations.id"),
    ("repository_imports", "repositories.id"),
    ("repository_imports", "users.id"),
    ("repository_scans", "repositories.id"),
    ("repository_scans", "users.id"),
    ("repository_scans", "repository_imports.id"),
    ("scan_findings", "repository_scans.id"),
    ("scan_findings", "repositories.id"),
    ("monitored_apis", "users.id"),
    ("monitored_apis", "repositories.id"),
    ("monitored_apis", "repository_scans.id"),
    ("monitor_sources", "monitored_apis.id"),
    ("api_change_events", "monitored_apis.id"),
    ("api_change_events", "monitor_sources.id"),
    ("api_change_events", "repositories.id"),
    ("api_change_events", "users.id"),
    ("pull_requests", "repositories.id"),
    ("pull_requests", "users.id"),
    ("pull_requests", "monitored_apis.id"),
    ("pull_requests", "api_change_events.id"),
}


def test_metadata_contains_all_models() -> None:
    """Importing app.models registers exactly the five expected tables."""
    assert set(Base.metadata.tables) == EXPECTED_TABLES


def test_unique_constraints_present() -> None:
    """All logical uniqueness constraints exist (plus unique user email)."""
    names = {
        constraint.name
        for table in Base.metadata.tables.values()
        for constraint in table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert names == EXPECTED_UNIQUE_CONSTRAINTS
    assert User.__table__.c.email.unique is True


def test_foreign_keys_point_at_expected_tables() -> None:
    """Every foreign key references the intended parent table/column."""
    actual = {
        (table.name, fk.column.table.name + "." + fk.column.name)
        for table in Base.metadata.tables.values()
        for fk in table.foreign_keys
    }
    assert actual == EXPECTED_FOREIGN_KEYS


def test_relationships_configured() -> None:
    """Bidirectional relationships exist on both sides of each link."""
    assert set(User.__mapper__.relationships.keys()) == {
        "github_installations",
        "repositories",
        "repository_imports",
        "repository_scans",
        "monitored_apis",
        "change_events",
        "pull_requests",
    }
    assert set(Repository.__mapper__.relationships.keys()) == {
        "user",
        "github_installation",
        "api_integrations",
        "imports",
        "scans",
        "scan_findings",
        "monitored_apis",
        "change_events",
        "pull_requests",
    }
    assert "monitoring_sources" in APIIntegration.__mapper__.relationships
    assert "api_integration" in MonitoringSource.__mapper__.relationships


def _build_graph(session: Session) -> MonitoringSource:
    """Insert one row of each model, linked through relationships."""
    user = User(email="dev@example.com", password_hash="placeholder-hash")
    installation = GitHubInstallation(
        user=user, installation_id=424242, account_login="octo-org"
    )
    repository = Repository(
        user=user,
        github_installation=installation,
        github_repo_id=987654,
        name="demo",
        full_name="octo-org/demo",
        default_branch="main",
    )
    integration = APIIntegration(
        repository=repository,
        provider="stripe",
        integration_type="rest",
        base_url="https://api.stripe.com",
    )
    source = MonitoringSource(
        api_integration=integration,
        source_type="openapi",
        source_url="https://api.stripe.com/openapi.json",
    )
    session.add_all([user, installation, repository, integration, source])
    session.commit()
    return source


def test_insert_graph_and_traverse_relationships(db_session: Session) -> None:
    """A full object graph round-trips through the relationships."""
    source = _build_graph(db_session)

    assert isinstance(source.id, uuid.UUID)
    assert source.created_at is not None
    assert source.updated_at is not None
    assert source.is_active is True
    assert source.last_checked_at is None

    repo = db_session.scalar(
        select(Repository).where(Repository.full_name == "octo-org/demo")
    )
    assert repo is not None
    assert repo.user.email == "dev@example.com"
    assert repo.github_installation.account_login == "octo-org"
    assert repo.api_integrations[0].provider == "stripe"
    assert (
        repo.api_integrations[0]
        .monitoring_sources[0]
        .source_url.endswith("openapi.json")
    )


def test_duplicate_email_rejected(db_session: Session) -> None:
    """users.email is unique at the database level."""
    _build_graph(db_session)
    db_session.add(User(email="dev@example.com", password_hash="other-hash"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_duplicate_installation_rejected(db_session: Session) -> None:
    """(user_id, installation_id) cannot be linked twice."""
    _build_graph(db_session)
    user = db_session.scalar(select(User))
    assert user is not None
    db_session.add(
        GitHubInstallation(
            user_id=user.id, installation_id=424242, account_login="octo-org"
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_deleting_user_cascades_to_children(db_session: Session) -> None:
    """Deleting a user removes installations, repos, integrations, sources."""
    _build_graph(db_session)
    user = db_session.scalar(select(User))
    assert user is not None
    db_session.delete(user)
    db_session.commit()

    for model in (
        User,
        GitHubInstallation,
        Repository,
        APIIntegration,
        MonitoringSource,
    ):
        count = db_session.scalar(select(func.count()).select_from(model))
        assert count == 0, model.__tablename__


def test_engine_type_hint_is_sqlalchemy_engine(db_session: Session) -> None:
    """Sanity check the fixture session is bound to a real Engine."""
    bind = db_session.get_bind()
    assert isinstance(bind, Engine)
