"""Structured logging and request-ID middleware tests."""

import json
import logging
import sys

import pytest
from fastapi.testclient import TestClient

from app.core.logging import (
    StructuredJSONFormatter,
    configure_logging,
    get_logger,
    reset_job_id,
    reset_request_id,
    set_job_id,
    set_request_id,
)


def _make_record(
    message: str = "hello %s",
    args: tuple[object, ...] = ("world",),
    exc_info: tuple[type[BaseException], BaseException, object] | None = None,
) -> logging.LogRecord:
    return logging.LogRecord(
        name="app.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=args,
        exc_info=exc_info,  # type: ignore[arg-type]
    )


def test_json_formatter_includes_core_fields() -> None:
    """JSON output carries timestamp/level/logger/message."""
    payload = json.loads(StructuredJSONFormatter().format(_make_record()))
    assert payload["logger"] == "app.test"
    assert payload["level"] == "INFO"
    assert payload["message"] == "hello world"
    assert payload["timestamp"]


def test_json_formatter_includes_request_and_job_ids() -> None:
    """Context-bound request_id/job_id appear in formatted output."""
    formatter = StructuredJSONFormatter()
    request_token = set_request_id("req-42")
    job_token = set_job_id("job-99")
    try:
        payload = json.loads(formatter.format(_make_record()))
    finally:
        reset_request_id(request_token)
        reset_job_id(job_token)
    assert payload["request_id"] == "req-42"
    assert payload["job_id"] == "job-99"


def test_json_formatter_includes_exception() -> None:
    """Exceptions are rendered into the JSON payload with their type."""
    try:
        raise ZeroDivisionError("division by zero")
    except ZeroDivisionError:
        record = _make_record(message="boom", args=(), exc_info=sys.exc_info())
    payload = json.loads(StructuredJSONFormatter().format(record))
    assert "ZeroDivisionError" in payload["exception"]


def test_configure_logging_text_format(capsys: pytest.CaptureFixture[str]) -> None:
    """Text format remains available and replaces (not stacks) handlers."""
    configure_logging("INFO", "text")
    try:
        get_logger("app.test.text").info("plain text message")
        output = capsys.readouterr().out
    finally:
        configure_logging("INFO", "json")
    assert "plain text message" in output
    assert output.count("plain text message") == 1


def test_request_id_echoed_when_provided(client: TestClient) -> None:
    """A client-supplied X-Request-ID is echoed on the response."""
    response = client.get("/", headers={"X-Request-ID": "test-request-1"})
    assert response.status_code == 200
    assert response.headers["x-request-id"] == "test-request-1"


def test_request_id_generated_when_absent(client: TestClient) -> None:
    """Without the header, the server generates a request ID."""
    response = client.get("/")
    assert response.status_code == 200
    assert response.headers.get("x-request-id")


def test_request_completed_log_carries_request_id(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Middleware logs include the request_id (and no sensitive data)."""
    with caplog.at_level(logging.INFO, logger="app.core.middleware"):
        response = client.get(
            "/api/v1/health", headers={"X-Request-ID": "req-logged-1"}
        )
    assert response.status_code == 200
    records = [
        record
        for record in caplog.records
        if record.getMessage().startswith("Request completed")
    ]
    assert records, "expected a 'Request completed' log record"
    assert records[-1].request_id == "req-logged-1"
    assert "Authorization" not in records[-1].getMessage()
