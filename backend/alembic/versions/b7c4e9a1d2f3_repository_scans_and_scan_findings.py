"""repository scans and scan findings tables

Revision ID: b7c4e9a1d2f3
Revises: 05f9f2a7a05a
Create Date: 2026-12-16 13:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7c4e9a1d2f3"
down_revision: str | Sequence[str] | None = "05f9f2a7a05a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSONB = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "repository_scans",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("repository_import_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("progress", sa.Integer(), nullable=False),
        sa.Column("celery_task_id", sa.String(length=255), nullable=True),
        sa.Column("workspace_id", sa.String(length=64), nullable=True),
        sa.Column("commit_sha", sa.String(length=64), nullable=True),
        sa.Column("languages", _JSONB, nullable=True),
        sa.Column("files_scanned", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("files_skipped", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("files_failed", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("total_findings", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("api_integrations", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("http_requests", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("sdk_dependencies", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unresolved_findings", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["repository_id"], ["repositories.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["repository_import_id"], ["repository_imports.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_repository_scans_celery_task_id"),
        "repository_scans",
        ["celery_task_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_repository_scans_repository_id"),
        "repository_scans",
        ["repository_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_repository_scans_repository_import_id"),
        "repository_scans",
        ["repository_import_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_repository_scans_status"), "repository_scans", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_repository_scans_user_id"), "repository_scans", ["user_id"], unique=False
    )
    op.create_index(
        "uq_repository_scans_active_repo_import",
        "repository_scans",
        ["repository_id", "repository_import_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('PENDING', 'PROCESSING')"),
        sqlite_where=sa.text("status IN ('PENDING', 'PROCESSING')"),
    )
    op.create_table(
        "scan_findings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("scan_id", sa.Uuid(), nullable=False),
        sa.Column("repository_id", sa.Uuid(), nullable=False),
        sa.Column("integration_type", sa.String(length=30), nullable=False),
        sa.Column("provider_name", sa.String(length=255), nullable=True),
        sa.Column("language", sa.String(length=50), nullable=False),
        sa.Column("framework", sa.String(length=100), nullable=True),
        sa.Column("url", sa.String(length=2048), nullable=True),
        sa.Column("url_template", sa.String(length=2048), nullable=True),
        sa.Column("original_expression", sa.Text(), nullable=True),
        sa.Column("http_method", sa.String(length=20), nullable=True),
        sa.Column("http_client_library", sa.String(length=100), nullable=True),
        sa.Column("sdk_name", sa.String(length=255), nullable=True),
        sa.Column("sdk_package", sa.String(length=255), nullable=True),
        sa.Column("dependency_version", sa.String(length=100), nullable=True),
        sa.Column("source_file", sa.String(length=1024), nullable=False),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("end_line_number", sa.Integer(), nullable=True),
        sa.Column("function_name", sa.String(length=255), nullable=True),
        sa.Column("class_name", sa.String(length=255), nullable=True),
        sa.Column("detection_method", sa.String(length=50), nullable=False),
        sa.Column("resolution_status", sa.String(length=30), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False, server_default="0.5"),
        sa.Column("evidence", _JSONB, nullable=False),
        sa.Column("dedup_key", sa.String(length=1024), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["scan_id"], ["repository_scans.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["repository_id"], ["repositories.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("scan_id", "dedup_key", name="uq_scan_findings_scan_dedup"),
    )
    op.create_index(
        op.f("ix_scan_findings_detection_method"),
        "scan_findings",
        ["detection_method"],
        unique=False,
    )
    op.create_index(
        op.f("ix_scan_findings_http_method"),
        "scan_findings",
        ["http_method"],
        unique=False,
    )
    op.create_index(
        op.f("ix_scan_findings_integration_type"),
        "scan_findings",
        ["integration_type"],
        unique=False,
    )
    op.create_index(
        op.f("ix_scan_findings_language"),
        "scan_findings",
        ["language"],
        unique=False,
    )
    op.create_index(
        op.f("ix_scan_findings_provider_name"),
        "scan_findings",
        ["provider_name"],
        unique=False,
    )
    op.create_index(
        op.f("ix_scan_findings_repository_id"),
        "scan_findings",
        ["repository_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_scan_findings_resolution_status"),
        "scan_findings",
        ["resolution_status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_scan_findings_scan_id"), "scan_findings", ["scan_id"], unique=False
    )
    op.create_index(
        op.f("ix_scan_findings_source_file"),
        "scan_findings",
        ["source_file"],
        unique=False,
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_scan_findings_source_file"), table_name="scan_findings")
    op.drop_index(op.f("ix_scan_findings_scan_id"), table_name="scan_findings")
    op.drop_index(
        op.f("ix_scan_findings_resolution_status"), table_name="scan_findings"
    )
    op.drop_index(op.f("ix_scan_findings_repository_id"), table_name="scan_findings")
    op.drop_index(op.f("ix_scan_findings_provider_name"), table_name="scan_findings")
    op.drop_index(op.f("ix_scan_findings_language"), table_name="scan_findings")
    op.drop_index(
        op.f("ix_scan_findings_integration_type"), table_name="scan_findings"
    )
    op.drop_index(op.f("ix_scan_findings_http_method"), table_name="scan_findings")
    op.drop_index(
        op.f("ix_scan_findings_detection_method"), table_name="scan_findings"
    )
    op.drop_table("scan_findings")
    op.drop_index("uq_repository_scans_active_repo_import", table_name="repository_scans")
    op.drop_index(op.f("ix_repository_scans_user_id"), table_name="repository_scans")
    op.drop_index(op.f("ix_repository_scans_status"), table_name="repository_scans")
    op.drop_index(
        op.f("ix_repository_scans_repository_import_id"), table_name="repository_scans"
    )
    op.drop_index(
        op.f("ix_repository_scans_repository_id"), table_name="repository_scans"
    )
    op.drop_index(
        op.f("ix_repository_scans_celery_task_id"), table_name="repository_scans"
    )
    op.drop_table("repository_scans")
