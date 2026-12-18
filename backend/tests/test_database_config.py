"""Tests for database configuration and the session dependency."""

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import database as database_module
from app.core.config import Settings, get_settings
from app.core.database import get_db

POSTGRES_ENV_VARS = [
    "DATABASE_URL",
    "POSTGRES_HOST",
    "POSTGRES_PORT",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    "POSTGRES_DB",
]


@pytest.fixture(autouse=True)
def _clean_postgres_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate settings tests from the host environment."""
    for name in POSTGRES_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_settings_build_url_from_postgres_parts() -> None:
    """Without DATABASE_URL the URL is composed from POSTGRES_* parts."""
    url = Settings().resolved_database_url
    assert url.startswith("postgresql+psycopg://app_user:")
    assert "@localhost:5432/universal_api" in url


def test_settings_read_postgres_env_vars(monkeypatch: pytest.MonkeyPatch) -> None:
    """POSTGRES_* environment variables feed the composed URL."""
    monkeypatch.setenv("POSTGRES_HOST", "db.internal")
    monkeypatch.setenv("POSTGRES_PORT", "5544")
    monkeypatch.setenv("POSTGRES_DB", "other_db")
    url = Settings().resolved_database_url
    assert "@db.internal:5544/other_db" in url


def test_database_url_env_var_takes_precedence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An explicit DATABASE_URL wins over the POSTGRES_* parts."""
    monkeypatch.setenv("DATABASE_URL", "postgresql+psycopg://u:p@somehost:9999/somedb")
    assert Settings().resolved_database_url == (
        "postgresql+psycopg://u:p@somehost:9999/somedb"
    )


def test_bare_postgresql_url_is_upgraded_to_psycopg() -> None:
    """A driver-less postgresql:// URL gains the +psycopg driver."""
    settings = Settings(database_url="postgresql://u:p@h:5432/db")
    assert settings.resolved_database_url == "postgresql+psycopg://u:p@h:5432/db"


def test_empty_database_url_falls_back_to_parts() -> None:
    """DATABASE_URL='' (as copied from .env.example) means 'unset'."""
    settings = Settings(database_url="")
    assert settings.database_url is None
    assert settings.resolved_database_url.startswith("postgresql+psycopg://")


def test_password_is_url_escaped() -> None:
    """Special characters in credentials are percent-escaped."""
    settings = Settings(postgres_password="p@ss:word", postgres_user="us er")
    url = settings.resolved_database_url
    assert "us%20er:p%40ss%3Aword@" in url


def test_get_settings_returns_cached_postgres_defaults() -> None:
    """The cached settings singleton exposes the same database config."""
    assert get_settings() is get_settings()
    assert get_settings().postgres_port == 5432


@pytest.fixture
def sqlite_session_factory(
    monkeypatch: pytest.MonkeyPatch,
) -> sessionmaker[Session]:
    """Point the module-level SessionLocal at an in-memory SQLite DB."""
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(database_module, "SessionLocal", factory)
    yield factory
    engine.dispose()


def test_get_db_yields_session_and_closes_it(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    """get_db yields a working session and cleans up afterwards."""
    generator: Generator[Session, None, None] = get_db()
    session = next(generator)
    assert isinstance(session, Session)
    assert session.execute(text("SELECT 1")).scalar_one() == 1
    with pytest.raises(StopIteration):
        next(generator)  # exhausts the generator -> finally: db.close()


def test_get_db_works_as_fastapi_dependency(
    sqlite_session_factory: sessionmaker[Session],
) -> None:
    """A real endpoint using Depends(get_db) can query the database."""
    from fastapi import Depends, FastAPI

    app = FastAPI()

    @app.get("/ping-db")
    def ping_db(
        db: Session = Depends(get_db),  # noqa: B008  (idiomatic FastAPI)
    ) -> dict[str, bool]:
        db.execute(text("SELECT 1"))
        return {"ok": True}

    response = TestClient(app).get("/ping-db")
    assert response.status_code == 200
    assert response.json() == {"ok": True}
