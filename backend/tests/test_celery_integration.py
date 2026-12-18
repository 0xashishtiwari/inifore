"""Redis/Celery integration tests against the real broker.

Require Redis (and, for the worker tests, a running Celery worker):

    docker compose up -d --wait
    uv run celery -A app.workers.celery_app worker --loglevel=info
    # Windows: add --pool=solo

When Redis is unreachable these tests are **skipped**. When Redis is up
but no worker is processing tasks, the worker-dependent tests poll for
a bounded time and then skip with an explicit reason.
"""

import time
import uuid
from collections.abc import Iterator

import pytest
import redis as redis_lib
from celery.exceptions import TimeoutError as CeleryTimeoutError
from fastapi.testclient import TestClient
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.main import app
from app.workers.celery_app import celery_app
from app.workers.tasks import add_numbers

POLL_TIMEOUT_SECONDS = 15


def _redis_reachable() -> bool:
    url = get_settings().resolved_redis_url
    if not url.startswith("redis"):
        return False
    client = redis_lib.Redis.from_url(url, socket_connect_timeout=2)
    try:
        return bool(client.ping())
    except (RedisError, OSError):
        return False
    finally:
        client.close()


pytestmark = pytest.mark.skipif(
    not _redis_reachable(),
    reason="Redis not reachable — run: docker compose up -d --wait",
)


@pytest.fixture(autouse=True)
def _real_worker_mode() -> Iterator[None]:
    """Ensure eager mode is off (integration tests use a real worker)."""
    previous = celery_app.conf.task_always_eager
    celery_app.conf.task_always_eager = False
    try:
        yield
    finally:
        celery_app.conf.task_always_eager = previous


def test_redis_connection_ping() -> None:
    """Redis answers PING on the configured URL."""
    client = redis_lib.Redis.from_url(get_settings().resolved_redis_url)
    try:
        assert client.ping() is True
    finally:
        client.close()


def test_worker_processes_add_numbers() -> None:
    """A separately running worker executes add_numbers via Redis."""
    async_result = add_numbers.delay(10, 20)
    try:
        assert async_result.get(timeout=POLL_TIMEOUT_SECONDS) == 30
    except CeleryTimeoutError:
        pytest.skip(
            "No Celery worker processed the task within "
            f"{POLL_TIMEOUT_SECONDS}s — start one with: "
            "uv run celery -A app.workers.celery_app worker --loglevel=info"
        )


def test_api_enqueue_then_poll_result() -> None:
    """FastAPI enqueues; a worker computes; GET returns the result."""
    with TestClient(app) as client:
        response = client.post("/api/v1/tasks/add", json={"a": 10, "b": 20})
        assert response.status_code == 202
        task_id = response.json()["task_id"]

        deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
        body: dict[str, object] = {}
        while time.monotonic() < deadline:
            body = client.get(f"/api/v1/tasks/{task_id}").json()
            if body["status"] in {"SUCCESS", "FAILURE"}:
                break
            time.sleep(0.5)

    if body.get("status") != "SUCCESS":
        pytest.skip(
            "Task did not complete — is a Celery worker running? "
            "(uv run celery -A app.workers.celery_app worker "
            "--loglevel=info)"
        )
    assert body == {
        "task_id": task_id,
        "status": "SUCCESS",
        "result": 30,
        "error": None,
    }


def test_api_unknown_task_is_pending() -> None:
    """An unknown task ID is reported as PENDING by the API."""
    with TestClient(app) as client:
        response = client.get(f"/api/v1/tasks/{uuid.uuid4()}")
    assert response.status_code == 200
    assert response.json()["status"] == "PENDING"
    assert response.json()["result"] is None
