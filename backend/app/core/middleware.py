"""Pure-ASGI middleware: request IDs and request logging.

Assigns (or echoes) an ``X-Request-ID`` per HTTP request, binds it to
the logging context so every log line for the request carries it, and
logs one ``request completed`` line per request. Only method, path,
status and duration are logged — never headers, bodies or query
strings, so no credentials can leak into logs.
"""

import time
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from app.core.logging import get_logger, reset_request_id, set_request_id

logger = get_logger(__name__)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]


class RequestIDMiddleware:
    """Bind a request_id to each HTTP request and echo it in responses."""

    def __init__(self, app: Callable[..., Awaitable[None]]) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Process one ASGI call, adding/echoing ``X-Request-ID``."""
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        raw_request_id = headers.get(b"x-request-id")
        request_id = (
            raw_request_id.decode("latin-1") if raw_request_id else str(uuid.uuid4())
        )
        token = set_request_id(request_id)
        started = time.perf_counter()
        status_code = 500

        async def send_with_request_id(message: Message) -> None:
            nonlocal status_code
            if message.get("type") == "http.response.start":
                status_code = int(message.get("status", 500))
                response_headers = list(message.get("headers") or [])
                response_headers.append((b"x-request-id", request_id.encode("latin-1")))
                message["headers"] = response_headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            logger.exception(
                "Unhandled exception during request",
                extra={"request_id": request_id},
            )
            raise
        finally:
            reset_request_id(token)

        logger.info(
            "Request completed method=%s path=%s status=%s duration_ms=%.1f",
            scope.get("method", "?"),
            scope.get("path", "?"),
            status_code,
            (time.perf_counter() - started) * 1000,
            extra={"request_id": request_id},
        )
