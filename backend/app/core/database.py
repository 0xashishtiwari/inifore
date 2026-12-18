"""SQLAlchemy engine, session factory, declarative base, FastAPI dependency.

The engine is created lazily (no connection is opened at import time),
sessions are provided per-request via :func:`get_db`, and the engine is
disposed from the application lifespan in :mod:`app.main`.
"""

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import get_settings


class Base(DeclarativeBase):
    """Declarative base shared by all ORM models and Alembic."""


settings = get_settings()

engine = create_engine(settings.resolved_database_url, pool_pre_ping=True)

SessionLocal = sessionmaker(
    bind=engine,
    autoflush=False,
    expire_on_commit=False,
)


def get_db() -> Generator[Session, None, None]:
    """Yield a database session for one request/operation, then close it.

    Transaction boundaries are the caller's responsibility: commit (or
    roll back) explicitly inside the ``with``/endpoint scope; the
    ``finally`` block guarantees the session is always cleaned up.
    """
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
