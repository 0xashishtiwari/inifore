"""Background-task endpoints (test endpoints backed by Celery/Redis).

Endpoints are plain ``def`` (not ``async def``) so FastAPI runs them in
its threadpool: enqueueing and reading results perform blocking Redis
I/O that must not block the event loop.
"""

from celery import states
from celery.result import AsyncResult
from fastapi import APIRouter, status

from app.schemas.tasks import (
    AddNumbersRequest,
    AddNumbersResponse,
    TaskStatusResponse,
)
from app.workers.celery_app import celery_app
from app.workers.tasks import add_numbers

router = APIRouter(tags=["tasks"])


@router.post(
    "/tasks/add",
    response_model=AddNumbersResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def enqueue_add_numbers(request: AddNumbersRequest) -> AddNumbersResponse:
    """Enqueue ``add_numbers(a, b)`` and return its task ID immediately.

    The calculation itself is *not* performed in the request; it runs
    later in a Celery worker process.
    """
    async_result = add_numbers.delay(request.a, request.b)
    return AddNumbersResponse(task_id=async_result.id)


@router.get("/tasks/{task_id}", response_model=TaskStatusResponse)
def get_task_status(task_id: str) -> TaskStatusResponse:
    """Return the status (and result/error, when available) of a task.

    An unknown ID is reported as ``PENDING`` (Celery cannot distinguish
    it from a task that has not started yet).
    """
    async_result = AsyncResult(task_id, app=celery_app)
    result: int | None = None
    error: str | None = None
    if async_result.status == states.FAILURE:
        error = str(async_result.result)
    elif async_result.ready() and async_result.successful():
        result = async_result.result
    return TaskStatusResponse(
        task_id=task_id,
        status=async_result.status,
        result=result,
        error=error,
    )
