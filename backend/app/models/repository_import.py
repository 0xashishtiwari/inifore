"""Repository import job model (secure cloning of a GitHub repository).

One row per import attempt: which repository/branch/commit is being
cloned, its lifecycle status (``PENDING → PROCESSING → COMPLETED`` or
``FAILED``), timing, sanitized error detail, and managed-storage
metadata for the cloned workspace. Installation tokens are never
stored here (or anywhere).
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.repository import Repository
    from app.models.repository_scan import RepositoryScan
    from app.models.user import User


class RepositoryImportStatus:
    """Import lifecycle states (stored as plain strings)."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"

    ALL = (PENDING, PROCESSING, COMPLETED, FAILED)
    ACTIVE = (PENDING, PROCESSING)


class RepositoryImport(TimestampMixin, Base):
    """One queued/completed/failed import of a repository at a pinned SHA."""

    __tablename__ = "repository_imports"
    __table_args__ = (
        # At most one active (PENDING/PROCESSING) import per
        # (repository, commit): a database-level backstop against
        # duplicate concurrent imports, on top of the service check.
        Index(
            "uq_repository_imports_active_repo_commit",
            "repository_id",
            "commit_sha",
            unique=True,
            postgresql_where=text("status IN ('PENDING', 'PROCESSING')"),
            sqlite_where=text("status IN ('PENDING', 'PROCESSING')"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # Denormalized owner for cheap authorization/history queries; the
    # authoritative ownership check still goes through Repository.
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    status: Mapped[str] = mapped_column(
        String(20), index=True, nullable=False, default=RepositoryImportStatus.PENDING
    )
    branch: Mapped[str] = mapped_column(String(255), nullable=False)
    commit_sha: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    celery_task_id: Mapped[str | None] = mapped_column(
        String(255), index=True, nullable=True
    )
    # Opaque managed-storage identifier (workspace directory name under
    # the configured imports root). Never a user-supplied path and
    # never exposed through the API.
    workspace_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    file_count: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    repository: Mapped["Repository"] = relationship(back_populates="imports")
    user: Mapped["User"] = relationship(back_populates="repository_imports")
    scans: Mapped[list["RepositoryScan"]] = relationship(
        back_populates="repository_import"
    )
