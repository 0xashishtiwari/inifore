"""Single-use, expiring state for the GitHub installation flow.

When an authenticated user initiates a GitHub App installation, the
server issues a cryptographically random ``state`` value and stores
only its SHA-256 hash here, bound to that user with an expiry. The
callback validates and *consumes* (deletes) the row, which provides
CSRF protection and replay resistance: a state can be used exactly
once, only before it expires, and only ever associates the resulting
installation with the user who initiated the flow.
"""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import DateTime, ForeignKey, String, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import CreatedAtMixin

if TYPE_CHECKING:
    from app.models.user import User


class GitHubInstallState(CreatedAtMixin, Base):
    """One pending GitHub installation attempt for one user."""

    __tablename__ = "github_install_states"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("users.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    # SHA-256 hex digest of the raw state token (the raw value is only
    # ever sent to the initiating user inside the install URL).
    state_hash: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False
    )
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), index=True, nullable=False
    )

    user: Mapped["User"] = relationship()
