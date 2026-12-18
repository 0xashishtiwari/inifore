"""Tests that Alembic is wired to the application metadata/settings."""

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

import app.models  # noqa: F401  (same import alembic/env.py performs)
from app.core.config import get_settings
from app.core.database import Base


def test_alembic_config_points_at_script_directory() -> None:
    """alembic.ini resolves to an existing script directory with revisions."""
    config = Config("alembic.ini")
    script_directory = ScriptDirectory.from_config(config)
    assert Path(script_directory.env_py_location).is_file()
    # The initial migration exists, so there is at least one head.
    assert script_directory.get_heads()


def test_env_py_uses_app_settings_and_metadata() -> None:
    """env.py builds its URL from Settings and targets Base.metadata."""
    env_py = Path("alembic/env.py").read_text(encoding="utf-8")
    assert "get_settings()" in env_py
    assert "resolved_database_url" in env_py
    assert "target_metadata = Base.metadata" in env_py


def test_model_metadata_available_for_autogenerate() -> None:
    """The metadata Alembic autogenerates from contains all thirteen tables."""
    import app.models as models_package  # noqa: F401

    assert set(Base.metadata.tables) == {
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
    # The URL Alembic will use is the settings-resolved one.
    assert get_settings().resolved_database_url.startswith("postgresql")
