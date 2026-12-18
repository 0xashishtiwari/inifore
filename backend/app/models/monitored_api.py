"""Monitoring models: agent candidates/approvals, sources, changes, PRs.

Lifecycle:

1. A scan completes -> the monitoring agent proposes one
   ``MonitoredAPI`` row per candidate integration
   (``approval_status=PENDING_REVIEW``).
2. The user approves selected candidates in the dashboard; approval
   freezes ``approved_snapshot`` (the exact integration as approved)
   and sets ``monitoring_status=ACTIVE``.
3. The monitor periodically fetches each ``MonitorSource`` (OpenAPI
   spec / docs / changelog), diffs it, and records ``ApiChangeEvent``
   rows.
4. Breaking changes can open a GitHub pull request, tracked by
   ``PullRequestRecord``.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import (
    Boolean,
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
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin
from app.models.repository_scan import JSON_TYPE

if TYPE_CHECKING:
    from app.models.contract_snapshot import (
        ContractDiscoveryAttempt,
        ContractSnapshot,
    )
    from app.models.repository import Repository
    from app.models.repository_scan import RepositoryScan
    from app.models.user import User


class ApprovalStatus:
    """User approval state for an agent candidate."""

    PENDING_REVIEW = "PENDING_REVIEW"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"
    ALL = (PENDING_REVIEW, APPROVED, REJECTED)


class MonitoringStatus:
    """Whether periodic checking is running for an approved API."""

    NOT_STARTED = "NOT_STARTED"
    ACTIVE = "ACTIVE"
    PAUSED = "PAUSED"
    ALL = (NOT_STARTED, ACTIVE, PAUSED)


class ChangeSeverity:
    BREAKING = "BREAKING"
    NON_BREAKING = "NON_BREAKING"
    INFO = "INFO"
    ALL = (BREAKING, NON_BREAKING, INFO)


class ChangeStatus:
    NEW = "NEW"
    ACKNOWLEDGED = "ACKNOWLEDGED"
    PR_CREATED = "PR_CREATED"
    PR_FAILED = "PR_FAILED"
    RESOLVED = "RESOLVED"
    ALL = (NEW, ACKNOWLEDGED, PR_CREATED, PR_FAILED, RESOLVED)


class PullRequestStatus:
    PENDING = "PENDING"
    CREATED = "CREATED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"
    ALL = (PENDING, CREATED, FAILED, SKIPPED)


class MonitoredAPI(TimestampMixin, Base):
    """One third-party API candidate/snapshot for a repository.

    Unique per (repository, integration_key): re-scans refresh the
    candidate fields, but an APPROVED row's ``approved_snapshot``
    (frozen at approval time) is never overwritten by a later scan.
    """

    __tablename__ = "monitored_apis"
    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "integration_key",
            name="uq_monitored_apis_repo_integration_key",
        ),
        Index(
            "ix_monitored_apis_user_approval",
            "user_id",
            "approval_status",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # Scan that most recently produced this candidate (history preserved
    # via approved_snapshot even if the scan row is later pruned).
    scan_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("repository_scans.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    integration_key: Mapped[str] = mapped_column(
        String(512), index=True, nullable=False
    )
    service_name: Mapped[str] = mapped_column(String(255), nullable=False)
    provider_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    hostname: Mapped[str | None] = mapped_column(String(255), index=True, nullable=True)
    base_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    sdk_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    http_client: Mapped[str | None] = mapped_column(String(100), nullable=True)
    eligibility: Mapped[str] = mapped_column(
        String(32), nullable=False, default="NOT_MONITORABLE", server_default="NOT_MONITORABLE"
    )
    agent_verdict: Mapped[str] = mapped_column(
        String(20), index=True, nullable=False, default="REVIEW", server_default="REVIEW"
    )
    agent_reasoning: Mapped[str] = mapped_column(Text, nullable=False, default="")
    agent_confidence: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.5, server_default="0.5"
    )
    agent_model: Mapped[str | None] = mapped_column(String(100), nullable=True)
    importance: Mapped[str] = mapped_column(
        String(20), nullable=False, default="UNKNOWN", server_default="UNKNOWN"
    )
    features: Mapped[list[str]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )
    operations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )
    source_files: Mapped[list[str]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )
    evidence: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )
    unresolved_items: Mapped[list[str]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )
    approval_status: Mapped[str] = mapped_column(
        String(20),
        index=True,
        nullable=False,
        default=ApprovalStatus.PENDING_REVIEW,
        server_default=ApprovalStatus.PENDING_REVIEW,
    )
    monitoring_status: Mapped[str] = mapped_column(
        String(20),
        nullable=False,
        default=MonitoringStatus.NOT_STARTED,
        server_default=MonitoringStatus.NOT_STARTED,
    )
    # Frozen copy of the integration exactly as approved by the user.
    approved_snapshot: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )
    approved_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_agent_run_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_change_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    repository: Mapped["Repository"] = relationship(back_populates="monitored_apis")
    user: Mapped["User"] = relationship(back_populates="monitored_apis")
    scan: Mapped["RepositoryScan | None"] = relationship()
    sources: Mapped[list["MonitorSource"]] = relationship(
        back_populates="monitored_api", cascade="all, delete-orphan"
    )
    change_events: Mapped[list["ApiChangeEvent"]] = relationship(
        back_populates="monitored_api", cascade="all, delete-orphan"
    )
    pull_requests: Mapped[list["PullRequestRecord"]] = relationship(
        back_populates="monitored_api", cascade="all, delete-orphan"
    )
    contract_snapshots: Mapped[list["ContractSnapshot"]] = relationship(
        back_populates="monitored_api", cascade="all, delete-orphan"
    )
    discovery_attempts: Mapped[list["ContractDiscoveryAttempt"]] = relationship(
        back_populates="monitored_api", cascade="all, delete-orphan"
    )


class MonitorSource(TimestampMixin, Base):
    """One watched URL for a monitored API (OpenAPI spec, docs, changelog…)."""

    __tablename__ = "monitor_sources"
    __table_args__ = (
        UniqueConstraint(
            "monitored_api_id",
            "source_url",
            name="uq_monitor_sources_api_url",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    monitored_api_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("monitored_apis.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # openapi | docs | changelog | endpoint | custom
    source_type: Mapped[str] = mapped_column(
        String(32), index=True, nullable=False, default="custom", server_default="custom"
    )
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    label: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # system (derived/curated) | agent (LLM-suggested, evidence-bound) | user
    origin: Mapped[str] = mapped_column(
        String(20), nullable=False, default="system", server_default="system"
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, server_default=text("true"), nullable=False, default=True
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # OK | ERROR | NOT_FOUND | BASELINE_SET | UNCHANGED | CHANGED
    last_status: Mapped[str | None] = mapped_column(String(32), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    content_hash: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # Trimmed OpenAPI fingerprint of the last fetched spec (see
    # app.agent.openapi_diff.fingerprint_contract); small by design.
    last_contract: Mapped[dict[str, Any] | None] = mapped_column(
        JSON_TYPE, nullable=True
    )

    monitored_api: Mapped["MonitoredAPI"] = relationship(back_populates="sources")
    change_events: Mapped[list["ApiChangeEvent"]] = relationship(
        back_populates="monitor_source", cascade="all, delete-orphan"
    )


class ApiChangeEvent(TimestampMixin, Base):
    """One detected change in a monitored API's contract or documentation."""

    __tablename__ = "api_change_events"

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
    change_type: Mapped[str] = mapped_column(
        String(40), index=True, nullable=False
    )  # OPENAPI_CHANGED | CONTENT_CHANGED
    severity: Mapped[str] = mapped_column(
        String(20), index=True, nullable=False, default=ChangeSeverity.INFO
    )
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    details: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON_TYPE, nullable=False, default=list
    )
    status: Mapped[str] = mapped_column(
        String(20),
        index=True,
        nullable=False,
        default=ChangeStatus.NEW,
        server_default=ChangeStatus.NEW,
    )

    monitored_api: Mapped["MonitoredAPI"] = relationship(back_populates="change_events")
    monitor_source: Mapped["MonitorSource | None"] = relationship(
        back_populates="change_events"
    )
    repository: Mapped["Repository"] = relationship(back_populates="change_events")
    user: Mapped["User"] = relationship(back_populates="change_events")
    pull_requests: Mapped[list["PullRequestRecord"]] = relationship(
        back_populates="change_event", cascade="all, delete-orphan"
    )


class PullRequestRecord(TimestampMixin, Base):
    """A GitHub pull request opened (or attempted) for an API change."""

    __tablename__ = "pull_requests"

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
    monitored_api_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("monitored_apis.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    change_event_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid,
        ForeignKey("api_change_events.id", ondelete="SET NULL"),
        index=True,
        nullable=True,
    )
    branch_name: Mapped[str] = mapped_column(String(255), nullable=False)
    base_branch: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    body: Mapped[str] = mapped_column(Text, nullable=False, default="")
    file_path: Mapped[str] = mapped_column(String(1024), nullable=False)
    pr_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    pr_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    commit_sha: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(
        String(20),
        index=True,
        nullable=False,
        default=PullRequestStatus.PENDING,
        server_default=PullRequestStatus.PENDING,
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    repository: Mapped["Repository"] = relationship(back_populates="pull_requests")
    user: Mapped["User"] = relationship(back_populates="pull_requests")
    monitored_api: Mapped["MonitoredAPI"] = relationship(back_populates="pull_requests")
    change_event: Mapped["ApiChangeEvent | None"] = relationship(
        back_populates="pull_requests"
    )
