"""API integration model (a third-party API/SDK used by a repository)."""

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import ForeignKey, String, UniqueConstraint, Uuid
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.monitoring_source import MonitoringSource
    from app.models.repository import Repository


class APIIntegration(TimestampMixin, Base):
    """Discovery record for one external API used by a repository.

    ``provider``/``integration_type`` examples: ``stripe``/``rest``,
    ``openai``/``sdk``. ``base_url`` is nullable because SDK integrations
    may not have one. One integration per (repository, provider, type).
    """

    __tablename__ = "api_integrations"
    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "provider",
            "integration_type",
            name="uq_api_integrations_repo_provider_type",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    repository_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("repositories.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    provider: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    integration_type: Mapped[str] = mapped_column(String(100), nullable=False)
    base_url: Mapped[str | None] = mapped_column(String(1024), nullable=True)

    repository: Mapped["Repository"] = relationship(back_populates="api_integrations")
    monitoring_sources: Mapped[list["MonitoringSource"]] = relationship(
        back_populates="api_integration",
        cascade="all, delete-orphan",
    )
