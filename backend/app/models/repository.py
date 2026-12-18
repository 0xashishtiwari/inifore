"""Repository model (a GitHub repository linked to the platform)."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.api_integration import APIIntegration
    from app.models.github_installation import GitHubInstallation
    from app.models.monitored_api import ApiChangeEvent, MonitoredAPI, PullRequestRecord
    from app.models.repository_import import RepositoryImport
    from app.models.repository_scan import RepositoryScan, ScanFinding
    from app.models.user import User


class Repository(TimestampMixin, Base):
    """A GitHub repository owned by a user under an installation."""

    __tablename__ = "repositories"
    __table_args__ = (
        UniqueConstraint(
            "github_installation_id",
            "github_repo_id",
            name="uq_repositories_installation_repo",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    github_installation_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("github_installations.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    github_repo_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    full_name: Mapped[str] = mapped_column(String(511), index=True, nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_private: Mapped[bool] = mapped_column(
        Boolean, server_default="false", nullable=False, default=False
    )
    # Nullable: a brand-new/empty GitHub repo may have no default branch yet.
    default_branch: Mapped[str | None] = mapped_column(String(255), nullable=True)
    html_url: Mapped[str | None] = mapped_column(String(2048), nullable=True)
    owner_login: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # GitHub's own updated_at for the repo (distinct from our sync timestamps).
    github_updated_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # False once a sync no longer returns this repo (access revoked/removed).
    # Historical rows are flagged, never silently deleted.
    is_accessible: Mapped[bool] = mapped_column(
        Boolean, server_default="true", nullable=False, default=True
    )

    user: Mapped["User"] = relationship(back_populates="repositories")
    github_installation: Mapped["GitHubInstallation"] = relationship(
        back_populates="repositories"
    )
    api_integrations: Mapped[list["APIIntegration"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
    imports: Mapped[list["RepositoryImport"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
    scans: Mapped[list["RepositoryScan"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
    scan_findings: Mapped[list["ScanFinding"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
    monitored_apis: Mapped[list["MonitoredAPI"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
    change_events: Mapped[list["ApiChangeEvent"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
    pull_requests: Mapped[list["PullRequestRecord"]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
