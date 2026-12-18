"""Celery/Redis configuration and eager task execution tests."""

import pytest

import app.workers.tasks  # noqa: F401  (registers tasks on celery_app)
from app.core.config import Settings, get_settings
from app.workers.celery_app import celery_app
from app.workers.tasks import add_numbers, worker_health_check

REDIS_ENV_VARS = [
    "REDIS_URL",
    "REDIS_HOST",
    "REDIS_PORT",
    "REDIS_DB",
    "CELERY_BROKER_URL",
    "CELERY_RESULT_BACKEND",
]


@pytest.fixture(autouse=True)
def _clean_redis_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Isolate settings tests from the host environment."""
    for name in REDIS_ENV_VARS:
        monkeypatch.delenv(name, raising=False)


def test_redis_url_built_from_parts() -> None:
    """Without REDIS_URL the URL is composed from REDIS_* parts."""
    assert Settings().resolved_redis_url == "redis://localhost:6379/0"


def test_redis_parts_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """REDIS_* environment variables feed the composed URL."""
    monkeypatch.setenv("REDIS_HOST", "redis.internal")
    monkeypatch.setenv("REDIS_PORT", "6380")
    monkeypatch.setenv("REDIS_DB", "2")
    assert Settings().resolved_redis_url == "redis://redis.internal:6380/2"


def test_broker_and_backend_default_to_redis_url() -> None:
    """Broker and result backend default to the resolved Redis URL."""
    settings = Settings()
    assert settings.resolved_celery_broker_url == settings.resolved_redis_url
    assert settings.resolved_celery_result_backend == settings.resolved_redis_url


def test_explicit_urls_take_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    """CELERY_BROKER_URL / CELERY_RESULT_BACKEND override the defaults."""
    monkeypatch.setenv("CELERY_BROKER_URL", "redis://broker-host:6379/0")
    monkeypatch.setenv("CELERY_RESULT_BACKEND", "redis://broker-host:6379/1")
    settings = Settings()
    assert settings.resolved_celery_broker_url == "redis://broker-host:6379/0"
    assert settings.resolved_celery_result_backend == "redis://broker-host:6379/1"


def test_empty_redis_urls_fall_back_to_parts() -> None:
    """Empty *_URL values (as in .env.example) mean 'unset'."""
    settings = Settings(redis_url="", celery_broker_url="", celery_result_backend="")
    assert settings.redis_url is None
    assert settings.resolved_redis_url == "redis://localhost:6379/0"


def test_celery_app_imports_and_uses_settings_urls() -> None:
    """celery_app is configured from the (cached) application settings."""
    settings = get_settings()
    assert celery_app.conf.broker_url == settings.resolved_celery_broker_url
    assert celery_app.conf.result_backend == settings.resolved_celery_result_backend
    assert celery_app.conf.broker_url.startswith("redis://")


def test_celery_json_serialization_and_tracking() -> None:
    """JSON-only serialization with started-state tracking and UTC."""
    assert celery_app.conf.task_serializer == "json"
    assert celery_app.conf.result_serializer == "json"
    assert list(celery_app.conf.accept_content) == ["json"]
    assert celery_app.conf.task_track_started is True
    assert str(celery_app.conf.timezone) == "UTC"


def test_tasks_registered() -> None:
    """Both application tasks are registered with the Celery app."""
    assert "app.workers.tasks.add_numbers" in celery_app.tasks
    assert "app.workers.tasks.worker_health_check" in celery_app.tasks


def test_add_numbers_executes_eagerly(eager_celery: None) -> None:
    """add_numbers returns the sum and yields a task ID (eager mode)."""
    result = add_numbers.delay(10, 20)
    assert result.id
    assert result.get(timeout=5) == 30


def test_worker_health_check_executes_eagerly(eager_celery: None) -> None:
    """The health-check task reports worker liveness."""
    assert worker_health_check.delay().get(timeout=5) == {"status": "ok"}
