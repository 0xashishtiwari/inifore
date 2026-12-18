"""Contract discovery models: immutable snapshots + discovery attempts.

Phase 1 stores *baselines*: the first valid contract discovered for an
approved API becomes its baseline snapshot.  Snapshots are immutable —
later discoveries append new rows; a valid baseline is never
overwritten by invalid or incomplete data.  Every discovery probe
(success or failure) is logged as a ``ContractDiscoveryAttempt`` for
provenance/auditing.  Change detection is a later phase and does not
read these tables yet beyond baseline selection.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin
from app.models.repository_scan import JSON_TYPE

if TYPE_CHECKING:
    from app.models.monitored_api import MonitorSource, MonitoredAPI
    from app.models.repository import Repository
    from app.models.user import User


class ContractSnapshot(TimestampMixin, Base):
    """One validated, normalized contract fetched for a monitored API."""

    __tablename__ = "contract_snapshots"
    __table_args__ = (
        Index(
            "uq_contract_snapshots_one_baseline",
            "monitored_api_id",
            unique=True,
            postgresql_where=text("is_baseline"),
            sqlite_where=text("is_baseline"),
        ),
        Index(
            "ix_contract_snapshots_api_created",
            "monitored_api_id",
            "created_at",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    monitored_api_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("monitored_apis.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    monitor_source_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("monitor_sources.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    # openapi | graphql | jsonschema
    contract_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    # user_provided | monitor_source | derived_origin | provider_catalog | manual
    discovery_method: Mapped[str] = mapped_column(
        String(32), nullable=False, default="manual", server_default="manual"
    )
    content_hash: Mapped[str] = mapped_column(String(128), nullable=False)
    normalized_hash: Mapped[str] = mapped_column(String(128), index=True, nullable=False)
    contract_version: Mapped[str | None] = mapped_column(String(255), nullable=True)
    fingerprint: Mapped[dict[str, Any]] = mapped_column(
        JSON_TYPE, nullable=False, default=dict
    )
    # Canonical normalized contract (sorted-key JSON).  Null when the
    # canonical form exceeded the storage cap (hash+fingerprint kept).
    normalized_contract: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )
    normalized_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    is_baseline: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    monitored_api: Mapped["MonitoredAPI"] = relationship(
        back_populates="contract_snapshots"
    )
    monitor_source: Mapped["MonitorSource | None"] = relationship()
    repository: Mapped["Repository"] = relationship()
    user: Mapped["User"] = relationship()


class ContractDiscoveryAttempt(TimestampMixin, Base):
    """Audit row for one discovery probe of one candidate URL."""

    __tablename__ = "contract_discovery_attempts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    monitored_api_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("monitored_apis.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    monitor_source_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("monitor_sources.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    candidate_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    discovery_method: Mapped[str] = mapped_column(String(32), nullable=False)
    # SUCCESS | UNCHANGED | INVALID_CONTRACT | UNREACHABLE | REJECTED_URL | ERROR
    status: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    normalized_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    contract_type: Mapped[str | None] = mapped_column(String(32), nullable=True)
    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("contract_snapshots.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    monitored_api: Mapped["MonitoredAPI"] = relationship(
        back_populates="discovery_attempts"
    )
    monitor_source: Mapped["MonitorSource | None"] = relationship()
    snapshot: Mapped["ContractSnapshot | None"] = relationship()
