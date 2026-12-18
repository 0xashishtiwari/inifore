"""Centralised structured (JSON) logging configuration.

Every log record is emitted as one JSON object per line with
``timestamp``, ``level``, ``logger`` and ``message``. Correlation IDs
are propagated with context variables so they appear on all records
emitted while handling a request (``request_id``) or a background
task (``job_id``) without threading them through call sites — and
without ever logging secrets (callers must not pass passwords, tokens
or authorization headers).
"""

import json
import logging
import sys
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
LOG_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)
_job_id_ctx: ContextVar[str | None] = ContextVar("job_id", default=None)

# Optional per-record fields copied into the JSON payload when present
# (set via ``extra={...}`` or the context variables above).
_CONTEXT_FIELDS = ("request_id", "job_id", "user_id", "github_installation_id")


def set_request_id(request_id: str) -> Token[str | None]:
    """Bind ``request_id`` to the current context; returns a reset token."""
    return _request_id_ctx.set(request_id)


def reset_request_id(token: Token[str | None]) -> None:
    """Restore the previous request_id context value."""
    _request_id_ctx.reset(token)


def get_request_id() -> str | None:
    """Return the request_id bound to the current context, if any."""
    return _request_id_ctx.get()


def set_job_id(job_id: str) -> Token[str | None]:
    """Bind ``job_id`` (Celery task id) to the current context."""
    return _job_id_ctx.set(job_id)


def reset_job_id(token: Token[str | None]) -> None:
    """Restore the previous job_id context value."""
    _job_id_ctx.reset(token)


def get_job_id() -> str | None:
    """Return the job_id bound to the current context, if any."""
    return _job_id_ctx.get()


class StructuredJSONFormatter(logging.Formatter):
    """Format log records as single-line JSON objects."""

    def format(self, record: logging.LogRecord) -> str:
        """Render ``record`` as JSON with context fields and exception."""
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        context_values: dict[str, Any] = {
            "request_id": get_request_id(),
            "job_id": get_job_id(),
        }
        for field in _CONTEXT_FIELDS:
            value = getattr(record, field, None)
            if value is None:
                value = context_values.get(field)
            if value is not None:
                payload[field] = value
        if record.exc_info and record.exc_info[0] is not None:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str = "INFO", log_format: str = "json") -> None:
    """Configure root logging with a single shared handler.

    Safe to call from both the FastAPI lifespan and Celery worker
    signals: existing root handlers are replaced (never stacked, so no
    duplicated lines), and uvicorn/Celery loggers are pointed at the
    root configuration. ``log_format`` is ``"json"`` (default) or
    ``"text"`` for the legacy human-readable format.
    """
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    handler = logging.StreamHandler(sys.stdout)
    if log_format.lower() == "json":
        handler.setFormatter(StructuredJSONFormatter())
    else:
        handler.setFormatter(logging.Formatter(LOG_FORMAT, LOG_DATE_FORMAT))

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(numeric_level)

    # Let uvicorn/Celery loggers use the root handler instead of their
    # own (avoids duplicate or differently-formatted lines).
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access", "celery"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True


def get_logger(name: str) -> logging.Logger:
    """Return a module-level logger for ``name``."""
    return logging.getLogger(name)
