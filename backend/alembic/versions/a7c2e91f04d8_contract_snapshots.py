"""Contract snapshots and discovery attempts (Phase 1 contract discovery).

Revision ID: a7c2e91f04d8
Revises: f3a9c1e84b52
Create Date: 2026-12-17 13:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "a7c2e91f04d8"
down_revision: str | Sequence[str] | None = "f3a9c1e84b52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "contract_snapshots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("monitored_api_id", sa.Uuid(), nullable=False),
        sa.Column("monitor_source_id", sa.Uuid(), nullable=True),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("source_url", sa.String(length=2048), nullable=False),
        sa.Column("contract_type", sa.String(length=32), nullable=False),
        sa.Column("discovery_method", sa.String(length=32), nullable=False, server_default="manual"),
        sa.Column("content_hash", sa.String(length=128), nullable=False),
        sa.Column("normalized_hash", sa.String(length=128), nullable=False),
        sa.Column("contract_version", sa.String(length=255), nullable=True),
        sa.Column("fingerprint", sa.JSON(), nullable=False),
        sa.Column("normalized_contract", sa.JSON(), nullable=True),
        sa.Column("normalized_truncated", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("is_baseline", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["monitored_api_id"], ["monitored_apis.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["monitor_source_id"], ["monitor_sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "uq_contract_snapshots_one_baseline",
        "contract_snapshots",
        ["monitored_api_id"],
        unique=True,
        postgresql_where=sa.text("is_baseline"),
        sqlite_where=sa.text("is_baseline"),
    )
    op.create_index("ix_contract_snapshots_api_created", "contract_snapshots", ["monitored_api_id", "created_at"], unique=False)
    op.create_index(op.f("ix_contract_snapshots_monitored_api_id"), "contract_snapshots", ["monitored_api_id"], unique=False)
    op.create_index(op.f("ix_contract_snapshots_monitor_source_id"), "contract_snapshots", ["monitor_source_id"], unique=False)
    op.create_index(op.f("ix_contract_snapshots_repository_id"), "contract_snapshots", ["repository_id"], unique=False)
    op.create_index(op.f("ix_contract_snapshots_user_id"), "contract_snapshots", ["user_id"], unique=False)
    op.create_index(op.f("ix_contract_snapshots_contract_type"), "contract_snapshots", ["contract_type"], unique=False)
    op.create_index(op.f("ix_contract_snapshots_normalized_hash"), "contract_snapshots", ["normalized_hash"], unique=False)

    op.create_table(
        "contract_discovery_attempts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("monitored_api_id", sa.Uuid(), nullable=False),
        sa.Column("monitor_source_id", sa.Uuid(), nullable=True),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("candidate_url", sa.String(length=2048), nullable=False),
        sa.Column("discovery_method", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(length=128), nullable=True),
        sa.Column("normalized_hash", sa.String(length=128), nullable=True),
        sa.Column("contract_type", sa.String(length=32), nullable=True),
        sa.Column("snapshot_id", sa.Uuid(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("attempted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["monitored_api_id"], ["monitored_apis.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["monitor_source_id"], ["monitor_sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["snapshot_id"], ["contract_snapshots.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_contract_discovery_attempts_monitored_api_id"), "contract_discovery_attempts", ["monitored_api_id"], unique=False)
    op.create_index(op.f("ix_contract_discovery_attempts_monitor_source_id"), "contract_discovery_attempts", ["monitor_source_id"], unique=False)
    op.create_index(op.f("ix_contract_discovery_attempts_repository_id"), "contract_discovery_attempts", ["repository_id"], unique=False)
    op.create_index(op.f("ix_contract_discovery_attempts_user_id"), "contract_discovery_attempts", ["user_id"], unique=False)
    op.create_index(op.f("ix_contract_discovery_attempts_status"), "contract_discovery_attempts", ["status"], unique=False)
    op.create_index(op.f("ix_contract_discovery_attempts_snapshot_id"), "contract_discovery_attempts", ["snapshot_id"], unique=False)


def downgrade() -> None:
    op.drop_table("contract_discovery_attempts")
    op.drop_table("contract_snapshots")
