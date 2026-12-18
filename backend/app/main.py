"""FastAPI application entry point.

Run with::

    uv run uvicorn app.main:app --reload
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.database import engine
from app.core.logging import configure_logging, get_logger
from app.core.middleware import RequestIDMiddleware
from app.schemas.root import RootResponse

settings = get_settings()
logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Application lifespan: configure logging on startup/shutdown."""
    configure_logging(settings.log_level, settings.log_format)
    logger.info(
        "Starting %s (version=%s, environment=%s)",
        settings.app_name,
        settings.app_version,
        settings.environment,
    )
    yield
    engine.dispose()
    logger.info("Shutting down %s", settings.app_name)


app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    lifespan=lifespan,
)

app.add_middleware(RequestIDMiddleware)

app.include_router(api_router, prefix=settings.api_v1_prefix)


@app.get("/", response_model=RootResponse, tags=["root"])
async def root() -> RootResponse:
    """Root endpoint identifying the running service."""
    return RootResponse(
        message="Inifore is running",
        version=settings.app_version,
    )
