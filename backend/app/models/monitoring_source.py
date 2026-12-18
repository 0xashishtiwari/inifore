"""Monitoring source model (where to watch for API changes)."""

import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base
from app.models.mixins import TimestampMixin

if TYPE_CHECKING:
    from app.models.api_integration import APIIntegration


class MonitoringSource(TimestampMixin, Base):
    """One watched source for an API integration.

    ``source_type`` examples: ``openapi``, ``changelog``, ``docs``,
    ``sdk_release``. A given URL is watched at most once per integration.
    """

    __tablename__ = "monitoring_sources"
    __table_args__ = (
        UniqueConstraint(
            "api_integration_id",
            "source_url",
            name="uq_monitoring_sources_integration_url",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    api_integration_id: Mapped[uuid.UUID] = mapped_column(
        Uuid,
        ForeignKey("api_integrations.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    source_type: Mapped[str] = mapped_column(String(100), index=True, nullable=False)
    source_url: Mapped[str] = mapped_column(String(2048), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, server_default=text("true"), nullable=False, default=True
    )
    last_checked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    api_integration: Mapped["APIIntegration"] = relationship(
        back_populates="monitoring_sources"
    )
