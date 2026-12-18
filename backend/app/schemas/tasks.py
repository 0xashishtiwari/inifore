"""Request/response schemas for the background-task test endpoints."""

from pydantic import BaseModel, Field


class AddNumbersRequest(BaseModel):
    """Request body for ``POST /api/v1/tasks/add``."""

    a: int
    b: int


class AddNumbersResponse(BaseModel):
    """Response for an enqueued task: its Celery task ID."""

    task_id: str


class TaskStatusResponse(BaseModel):
    """Response for ``GET /api/v1/tasks/{task_id}``.

    ``status`` is Celery's canonical state (``PENDING``, ``STARTED``,
    ``SUCCESS``, ``FAILURE``, ...). ``result`` is set on ``SUCCESS``;
    ``error`` is set on ``FAILURE``.
    """

    task_id: str
    status: str
    result: int | None = Field(default=None)
    error: str | None = Field(default=None)
