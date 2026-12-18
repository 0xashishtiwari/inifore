"""API tests for the Celery-backed task endpoints (hermetic)."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

import app.api.v1.tasks as tasks_module


class FakeAsyncResult:
    """Stand-in for celery.result.AsyncResult with preset state."""

    def __init__(
        self,
        task_id: str,
        *,
        app: object = None,
        status: str = "PENDING",
        result: object = None,
    ) -> None:
        self.id = task_id
        self.status = status
        self.result = result

    def ready(self) -> bool:
        return self.status in {"SUCCESS", "FAILURE"}

    def successful(self) -> bool:
        return self.status == "SUCCESS"


def _patch_async_result(
    monkeypatch: pytest.MonkeyPatch, status: str, result: object
) -> None:
    def factory(task_id: str, app: object = None) -> FakeAsyncResult:
        return FakeAsyncResult(task_id, app=app, status=status, result=result)

    monkeypatch.setattr(tasks_module, "AsyncResult", factory)


def test_post_add_enqueues_and_returns_task_id(
    client: TestClient, eager_celery: None
) -> None:
    """POST /tasks/add returns 202 with a task ID (no inline execution)."""
    response = client.post("/api/v1/tasks/add", json={"a": 10, "b": 20})
    assert response.status_code == 202
    body = response.json()
    assert set(body) == {"task_id"}
    assert isinstance(body["task_id"], str) and body["task_id"]


@pytest.mark.parametrize(
    "payload",
    [{"a": "ten", "b": 20}, {"a": 10}, {"b": 20}, {"a": 1.5, "b": 2}],
)
def test_post_add_validates_request(client: TestClient, payload: Any) -> None:
    """Invalid payloads are rejected with 422 by Pydantic validation."""
    response = client.post("/api/v1/tasks/add", json=payload)
    assert response.status_code == 422


@pytest.mark.parametrize(
    (
        "celery_status",
        "fake_result",
        "expected_status",
        "expected_result",
        "expected_error",
    ),
    [
        ("PENDING", None, "PENDING", None, None),
        ("STARTED", None, "STARTED", None, None),
        ("SUCCESS", 30, "SUCCESS", 30, None),
        ("FAILURE", ValueError("boom"), "FAILURE", None, "boom"),
    ],
)
def test_get_task_status_mapping(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    celery_status: str,
    fake_result: object,
    expected_status: str,
    expected_result: int | None,
    expected_error: str | None,
) -> None:
    """GET /tasks/{id} maps Celery states to the API response shape."""
    _patch_async_result(monkeypatch, celery_status, fake_result)
    response = client.get("/api/v1/tasks/some-task-id")
    assert response.status_code == 200
    assert response.json() == {
        "task_id": "some-task-id",
        "status": expected_status,
        "result": expected_result,
        "error": expected_error,
    }
