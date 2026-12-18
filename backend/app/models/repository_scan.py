"""Repository scan job and finding models.

One ``RepositoryScan`` row per scan attempt (history is preserved);
its ``ScanFinding`` rows are the normalized discoveries for that
attempt.  Evidence is stored as JSON (JSONB on PostgreSQL) and never
contains secret values — the scanner redacts before persistence.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    JSON,
    BigInteger,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.repository import Repository
    from app.models.repository_import import RepositoryImport
    from app.models.user import User

# JSONB on PostgreSQL, plain JSON elsewhere (SQLite tests).
JSON_TYPE = JSON().with_variant(JSONB, "postgresql")


class RepositoryScanStatus:
    """Scan lifecycle states (stored as plain strings)."""

    PENDING = "PENDING"
    PROCESSING = "PROCESSING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"

    ALL = (PENDING, PROCESSING, COMPLETED, FAILED)
    ACTIVE = (PENDING, PROCESSING)


class RepositoryScan(TimestampMixin, Base):
    """One queued/completed/failed scan of an imported workspace."""

    __tablename__ = "repository_scans"
    __table_args__ = (
        # At most one active scan per (repository, import): DB-level
        # backstop on top of the service-level check.
        Index(
            "uq_repository_scans_active_repo_import",
            "repository_id",
            "repository_import_id",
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
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    repository_import_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("repository_imports.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    status: Mapped[str] = mapped_column(
        String(20), index=True, nullable=False, default=RepositoryScanStatus.PENDING
    )
    progress: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    celery_task_id: Mapped[str | None] = mapped_column(
        String(255), index=True, nullable=True
    )
    # Snapshot of the import's workspace/commit at creation time.
    # Internal only: never exposed through the API.
    workspace_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    languages: Mapped[dict[str, Any] | None] = mapped_column(JSON_TYPE, nullable=True)
    files_scanned: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    files_skipped: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    files_failed: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    total_findings: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    api_integrations: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    http_requests: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    sdk_dependencies: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    unresolved_findings: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    repository: Mapped["Repository"] = relationship(back_populates="scans")
    user: Mapped["User"] = relationship(back_populates="repository_scans")
    repository_import: Mapped["RepositoryImport | None"] = relationship(
        back_populates="scans"
    )
    findings: Mapped[list["ScanFinding"]] = relationship(
        back_populates="scan", cascade="all, delete-orphan"
    )


class ScanFinding(TimestampMixin, Base):
    """One normalized API-integration discovery within a scan."""

    __tablename__ = "scan_findings"
    __table_args__ = (
        UniqueConstraint("scan_id", "dedup_key", name="uq_scan_findings_scan_dedup"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    scan_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("repository_scans.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    integration_type: Mapped[str] = mapped_column(
        String(30), index=True, nullable=False
    )
    provider_name: Mapped[str | None] = mapped_column(
        String(255), index=True, nullable=True
    )
    language: Mapped[str] = mapped_column(String(50), index=True, nullable=False)
    framework: Mapped[str | None] = mapped_column(String(100), nullable=True)
    url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    url_template: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    original_expression: Mapped[str | None] = mapped_column(Text, nullable=True)
    http_method: Mapped[str | None] = mapped_column(
        String(20), index=True, nullable=True
    )
    http_client_library: Mapped[str | None] = mapped_column(String(100), nullable=True)
    sdk_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    sdk_package: Mapped[str | None] = mapped_column(String(255), nullable=True)
    dependency_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    source_file: Mapped[str] = mapped_column(String(1024), index=True, nullable=False)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    end_line_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    function_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    class_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    detection_method: Mapped[str] = mapped_column(
        String(50), index=True, nullable=False
    )
    resolution_status: Mapped[str] = mapped_column(
        String(30), index=True, nullable=False
    )
    # Endpoint classification: THIRD_PARTY_API / INTERNAL_API /
    # LOCAL_OR_DEVELOPMENT / CONFIGURATION_OR_DOCUMENTATION /
    # UNKNOWN_EXTERNAL (see app.scanner.classification).
    api_classification: Mapped[str] = mapped_column(
        String(32),
        index=True,
        nullable=False,
        default="UNKNOWN_EXTERNAL",
        server_default="UNKNOWN_EXTERNAL",
    )
    integration_category: Mapped[str | None] = mapped_column(
        String(40), index=True, nullable=True
    )
    integration_key: Mapped[str | None] = mapped_column(
        String(512), index=True, nullable=True
    )
    usage_level: Mapped[str | None] = mapped_column(String(30), nullable=True)
    application_features: Mapped[list[str]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )
    importance: Mapped[str] = mapped_column(
        String(20), nullable=False, default="UNKNOWN", server_default="UNKNOWN"
    )
    hostname: Mapped[str | None] = mapped_column(String(255), index=True, nullable=True)
    endpoint_path: Mapped[str | None] = mapped_column(String(1024), nullable=True)
    base_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    classification_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.5, server_default="0.5"
    )
    evidence: Mapped[dict[str, Any]] = mapped_column(
        JSON_TYPE, nullable=False, default=dict
    )
    dedup_key: Mapped[str] = mapped_column(String(1024), nullable=False)

    scan: Mapped["RepositoryScan"] = relationship(back_populates="findings")
    repository: Mapped["Repository"] = relationship(back_populates="scan_findings")


# Friendly alias matching the "repository scan result" wording.
RepositoryScanFinding = ScanFinding
