"""Persist evidence-based integration categories and importance.

Revision ID: d1e4a6b8c2f0
Revises: c8d5f0a2b3e4
Create Date: 2026-12-16 15:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "d1e4a6b8c2f0"
down_revision: str | Sequence[str] | None = "c8d5f0a2b3e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "scan_findings",
        sa.Column("integration_category", sa.String(length=40), nullable=True),
    )
    op.add_column(
        "scan_findings",
        sa.Column("integration_key", sa.String(length=512), nullable=True),
    )
    op.add_column(
        "scan_findings",
        sa.Column("usage_level", sa.String(length=30), nullable=True),
    )
    op.add_column(
        "scan_findings",
        sa.Column(
            "application_features",
            sa.JSON(),
            nullable=False,
            server_default=sa.text("'[]'"),
        ),
    )
    op.add_column(
        "scan_findings",
        sa.Column(
            "importance",
            sa.String(length=20),
            nullable=False,
            server_default="UNKNOWN",
        ),
    )
    op.create_index(
        op.f("ix_scan_findings_integration_category"),
        "scan_findings",
        ["integration_category"],
        unique=False,
    )
    op.create_index(
        op.f("ix_scan_findings_integration_key"),
        "scan_findings",
        ["integration_key"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        op.f("ix_scan_findings_integration_key"), table_name="scan_findings"
    )
    op.drop_index(
        op.f("ix_scan_findings_integration_category"), table_name="scan_findings"
    )
    op.drop_column("scan_findings", "importance")
    op.drop_column("scan_findings", "application_features")
    op.drop_column("scan_findings", "usage_level")
    op.drop_column("scan_findings", "integration_key")
    op.drop_column("scan_findings", "integration_category")
