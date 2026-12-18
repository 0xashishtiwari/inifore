"""Monitoring agent tables: monitored APIs, sources, changes, PRs.

Revision ID: f3a9c1e84b52
Revises: d1e4a6b8c2f0
Create Date: 2026-12-17 12:00:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "f3a9c1e84b52"
down_revision: str | Sequence[str] | None = "d1e4a6b8c2f0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "monitored_apis",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("scan_id", sa.Uuid(), nullable=True),
        sa.Column("integration_key", sa.String(length=512), nullable=False),
        sa.Column("service_name", sa.String(length=255), nullable=False),
        sa.Column("provider_id", sa.String(length=100), nullable=True),
        sa.Column("hostname", sa.String(length=255), nullable=True),
        sa.Column("base_url", sa.String(length=2048), nullable=True),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("sdk_name", sa.String(length=255), nullable=True),
        sa.Column("http_client", sa.String(length=100), nullable=True),
        sa.Column(
            "eligibility",
            sa.String(length=32),
            nullable=False,
            server_default="NOT_MONITORABLE",
        ),
        sa.Column(
            "agent_verdict",
            sa.String(length=20),
            nullable=False,
            server_default="REVIEW",
        ),
        sa.Column("agent_reasoning", sa.Text(), nullable=False),
        sa.Column("agent_confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("agent_model", sa.String(length=100), nullable=True),
        sa.Column(
            "importance",
            sa.String(length=20),
            nullable=False,
            server_default="UNKNOWN",
        ),
        sa.Column("features", sa.JSON(), nullable=False),
        sa.Column("operations", sa.JSON(), nullable=False),
        sa.Column("source_files", sa.JSON(), nullable=False),
        sa.Column("evidence", sa.JSON(), nullable=False),
        sa.Column("unresolved_items", sa.JSON(), nullable=False),
        sa.Column(
            "approval_status",
            sa.String(length=20),
            nullable=False,
            server_default="PENDING_REVIEW",
        ),
        sa.Column(
            "monitoring_status",
            sa.String(length=20),
            nullable=False,
            server_default="NOT_STARTED",
        ),
        sa.Column("approved_snapshot", sa.JSON(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_agent_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_change_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["scan_id"], ["repository_scans.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "repository_id",
            "integration_key",
            name="uq_monitored_apis_repo_integration_key",
        ),
    )
    op.create_index("ix_monitored_apis_user_approval", "monitored_apis", ["user_id", "approval_status"], unique=False)
    op.create_index(op.f("ix_monitored_apis_repository_id"), "monitored_apis", ["repository_id"], unique=False)
    op.create_index(op.f("ix_monitored_apis_scan_id"), "monitored_apis", ["scan_id"], unique=False)
    op.create_index(op.f("ix_monitored_apis_integration_key"), "monitored_apis", ["integration_key"], unique=False)
    op.create_index(op.f("ix_monitored_apis_hostname"), "monitored_apis", ["hostname"], unique=False)
    op.create_index(op.f("ix_monitored_apis_agent_verdict"), "monitored_apis", ["agent_verdict"], unique=False)
    op.create_index(op.f("ix_monitored_apis_approval_status"), "monitored_apis", ["approval_status"], unique=False)
    op.create_index(op.f("ix_monitored_apis_user_id"), "monitored_apis", ["user_id"], unique=False)

    op.create_table(
        "monitor_sources",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("monitored_api_id", sa.Uuid(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False, server_default="custom"),
        sa.Column("source_url", sa.String(length=2048), nullable=False),
        sa.Column("label", sa.String(length=255), nullable=True),
        sa.Column("origin", sa.String(length=20), nullable=False, server_default="system"),
        sa.Column("is_active", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("last_checked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_status", sa.String(length=32), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("content_hash", sa.String(length=128), nullable=True),
        sa.Column("last_contract", sa.JSON(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["monitored_api_id"], ["monitored_apis.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("monitored_api_id", "source_url", name="uq_monitor_sources_api_url"),
    )
    op.create_index(op.f("ix_monitor_sources_monitored_api_id"), "monitor_sources", ["monitored_api_id"], unique=False)
    op.create_index(op.f("ix_monitor_sources_source_type"), "monitor_sources", ["source_type"], unique=False)

    op.create_table(
        "api_change_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("monitored_api_id", sa.Uuid(), nullable=False),
        sa.Column("monitor_source_id", sa.Uuid(), nullable=True),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("change_type", sa.String(length=40), nullable=False),
        sa.Column("severity", sa.String(length=20), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="NEW"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["monitored_api_id"], ["monitored_apis.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["monitor_source_id"], ["monitor_sources.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_api_change_events_monitored_api_id"), "api_change_events", ["monitored_api_id"], unique=False)
    op.create_index(op.f("ix_api_change_events_monitor_source_id"), "api_change_events", ["monitor_source_id"], unique=False)
    op.create_index(op.f("ix_api_change_events_repository_id"), "api_change_events", ["repository_id"], unique=False)
    op.create_index(op.f("ix_api_change_events_user_id"), "api_change_events", ["user_id"], unique=False)
    op.create_index(op.f("ix_api_change_events_change_type"), "api_change_events", ["change_type"], unique=False)
    op.create_index(op.f("ix_api_change_events_severity"), "api_change_events", ["severity"], unique=False)
    op.create_index(op.f("ix_api_change_events_status"), "api_change_events", ["status"], unique=False)

    op.create_table(
        "pull_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("monitored_api_id", sa.Uuid(), nullable=False),
        sa.Column("change_event_id", sa.Uuid(), nullable=True),
        sa.Column("branch_name", sa.String(length=255), nullable=False),
        sa.Column("base_branch", sa.String(length=255), nullable=False),
        sa.Column("title", sa.String(length=512), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("file_path", sa.String(length=1024), nullable=False),
        sa.Column("pr_url", sa.String(length=2048), nullable=True),
        sa.Column("pr_number", sa.Integer(), nullable=True),
        sa.Column("commit_sha", sa.String(length=64), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="PENDING"),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["repository_id"], ["repositories.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["monitored_api_id"], ["monitored_apis.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["change_event_id"], ["api_change_events.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_pull_requests_repository_id"), "pull_requests", ["repository_id"], unique=False)
    op.create_index(op.f("ix_pull_requests_user_id"), "pull_requests", ["user_id"], unique=False)
    op.create_index(op.f("ix_pull_requests_monitored_api_id"), "pull_requests", ["monitored_api_id"], unique=False)
    op.create_index(op.f("ix_pull_requests_change_event_id"), "pull_requests", ["change_event_id"], unique=False)
    op.create_index(op.f("ix_pull_requests_status"), "pull_requests", ["status"], unique=False)


def downgrade() -> None:
    op.drop_table("pull_requests")
    op.drop_table("api_change_events")
    op.drop_table("monitor_sources")
    op.drop_table("monitored_apis")
