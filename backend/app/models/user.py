"""User model."""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.github_installation import GitHubInstallation
    from app.models.monitored_api import ApiChangeEvent, MonitoredAPI, PullRequestRecord
    from app.models.repository import Repository
    from app.models.repository_import import RepositoryImport
    from app.models.repository_scan import RepositoryScan


class User(TimestampMixin, Base):
    """A platform user account. ``password_hash`` stores an Argon2id hash."""

    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(
        String(320), unique=True, index=True, nullable=False
    )
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)

    github_installations: Mapped[list["GitHubInstallation"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    repositories: Mapped[list["Repository"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    repository_imports: Mapped[list["RepositoryImport"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    repository_scans: Mapped[list["RepositoryScan"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    monitored_apis: Mapped[list["MonitoredAPI"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    change_events: Mapped[list["ApiChangeEvent"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
    pull_requests: Mapped[list["PullRequestRecord"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
    )
