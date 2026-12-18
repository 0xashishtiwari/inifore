"""GitHub App installation model."""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, ForeignKey, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.repository import Repository
    from app.models.user import User


class GitHubInstallation(TimestampMixin, Base):
    """A GitHub App installation belonging to exactly one user.

    ``installation_id`` is GitHub's numeric installation identifier and
    is unique per user (the same installation cannot be linked twice).
    """

    __tablename__ = "github_installations"
    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "installation_id",
            name="uq_github_installations_user_installation",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    installation_id: Mapped[int] = mapped_column(BigInteger, index=True, nullable=False)
    account_login: Mapped[str] = mapped_column(String(255), nullable=False)
    # GitHub account type from the installation ("User" / "Organization").
    # Nullable for rows created before this column existed.
    account_type: Mapped[str | None] = mapped_column(String(50), nullable=True)

    user: Mapped["User"] = relationship(back_populates="github_installations")
    repositories: Mapped[list["Repository"]] = relationship(
        back_populates="github_installation",
        cascade="all, delete-orphan",
    )
