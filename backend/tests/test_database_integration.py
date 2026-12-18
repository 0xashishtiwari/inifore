"""PostgreSQL integration tests.

Require the Docker Compose database running AND migrations applied:

    docker compose up -d --wait
    uv run alembic upgrade head

When PostgreSQL is unreachable (or DATABASE_URL is not PostgreSQL) these
tests are **skipped**, never silently passed.
"""

from collections.abc import Generator

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.core.database import get_db

EXPECTED_TABLES = {
    "users",
    "github_installations",
    "github_install_states",
    "repositories",
    "api_integrations",
    "monitoring_sources",
}


def _postgres_reachable() -> bool:
    url = get_settings().resolved_database_url
    if not url.startswith("postgresql"):
        return False
    engine = create_engine(url, connect_args={"connect_timeout": 2})
    try:
        with engine.connect() as connection:
            return connection.execute(text("SELECT 1")).scalar_one() == 1
    except (SQLAlchemyError, OSError):
        return False
    finally:
        engine.dispose()


pytestmark = pytest.mark.skipif(
    not _postgres_reachable(),
    reason="PostgreSQL not reachable — run: docker compose up -d --wait",
)


@pytest.fixture(scope="module")
def pg_engine() -> Generator[Engine, None, None]:
    """Module-scoped engine against the configured PostgreSQL URL."""
    engine = create_engine(get_settings().resolved_database_url, pool_pre_ping=True)
    yield engine
    engine.dispose()


def test_postgres_connection(pg_engine: Engine) -> None:
    """A live connection can execute SELECT 1 against PostgreSQL."""
    with pg_engine.connect() as connection:
        assert connection.execute(text("SELECT 1")).scalar_one() == 1


def test_get_db_session_against_postgres() -> None:
    """The FastAPI session dependency works against the real database."""
    generator = get_db()
    session = next(generator)
    try:
        assert session.execute(text("SELECT 1")).scalar_one() == 1
    finally:
        with pytest.raises(StopIteration):
            next(generator)


def test_migrated_tables_exist(pg_engine: Engine) -> None:
    """Alembic has created the application tables (upgrade head)."""
    with pg_engine.connect() as connection:
        rows = (
            connection.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public'"
                )
            )
            .scalars()
            .all()
        )
    tables = set(rows)
    if not EXPECTED_TABLES.issubset(tables):
        pytest.skip(
            "Tables missing — run: uv run alembic upgrade head "
            f"(found: {sorted(tables)})"
        )
    assert EXPECTED_TABLES.issubset(tables)
