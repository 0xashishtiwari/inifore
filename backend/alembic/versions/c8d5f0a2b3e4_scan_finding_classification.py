"""scan finding endpoint classification columns

Revision ID: c8d5f0a2b3e4
Revises: b7c4e9a1d2f3
Create Date: 2026-12-16 14:00:00.000000

Adds api_classification / hostname / endpoint_path / base_url /
classification_reason to scan_findings and backfills classification
for historical rows using only the evidence already stored
(integration type, URL/template shape). Rows without sufficient
evidence remain UNKNOWN_EXTERNAL.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "c8d5f0a2b3e4"
down_revision: str | Sequence[str] | None = "b7c4e9a1d2f3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "scan_findings",
        sa.Column(
            "api_classification",
            sa.String(length=32),
            nullable=False,
            server_default="UNKNOWN_EXTERNAL",
        ),
    )
    op.add_column(
        "scan_findings", sa.Column("hostname", sa.String(length=255), nullable=True)
    )
    op.add_column(
        "scan_findings",
        sa.Column("endpoint_path", sa.String(length=1024), nullable=True),
    )
    op.add_column(
        "scan_findings", sa.Column("base_url", sa.String(length=2048), nullable=True)
    )
    op.add_column(
        "scan_findings",
        sa.Column("classification_reason", sa.Text(), nullable=True),
    )
    op.create_index(
        op.f("ix_scan_findings_api_classification"),
        "scan_findings",
        ["api_classification"],
        unique=False,
    )
    op.create_index(
        op.f("ix_scan_findings_hostname"),
        "scan_findings",
        ["hostname"],
        unique=False,
    )

    # --- Backfill from stored evidence only (order matters) -----------
    # SDK usage is always an external provider.
    op.execute(
        "UPDATE scan_findings SET api_classification = 'THIRD_PARTY_API' "
        "WHERE integration_type = 'sdk'"
    )
    # Known-SDK dependency packages are external integrations.
    op.execute(
        "UPDATE scan_findings SET api_classification = 'THIRD_PARTY_API' "
        "WHERE integration_type = 'dependency' AND sdk_name IS NOT NULL"
    )
    # Local/development hosts in absolute URLs.
    op.execute(
        "UPDATE scan_findings SET api_classification = 'LOCAL_OR_DEVELOPMENT' "
        "WHERE url LIKE '%://localhost%' OR url LIKE '%://127.0.0.1%' "
        "OR url LIKE '%://0.0.0.0%' OR url LIKE '%://192.168.%' "
        "OR url LIKE '%://10.%' OR url LIKE '%://172.16.%' "
        "OR url LIKE '%://172.17.%' OR url LIKE '%://172.18.%' "
        "OR url LIKE '%://172.19.%' "
        "OR url LIKE '%://172.30.%' OR url LIKE '%://172.31.%'"
    )
    # Same-origin relative paths are the application's own routes.
    op.execute(
        "UPDATE scan_findings SET api_classification = 'INTERNAL_API' "
        "WHERE api_classification = 'UNKNOWN_EXTERNAL' "
        "AND url IS NULL AND url_template LIKE '/%'"
    )
    # JSON schema references in configuration are documentation, not APIs.
    op.execute(
        "UPDATE scan_findings SET api_classification = "
        "'CONFIGURATION_OR_DOCUMENTATION' "
        "WHERE api_classification = 'UNKNOWN_EXTERNAL' "
        "AND integration_type = 'configuration' "
        "AND url LIKE '%schema%.json'"
    )
    # Actual outbound HTTP requests to absolute external URLs.
    op.execute(
        "UPDATE scan_findings SET api_classification = 'THIRD_PARTY_API' "
        "WHERE api_classification = 'UNKNOWN_EXTERNAL' "
        "AND integration_type = 'direct_http' AND url LIKE 'http%'"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_scan_findings_hostname"), table_name="scan_findings")
    op.drop_index(
        op.f("ix_scan_findings_api_classification"), table_name="scan_findings"
    )
    op.drop_column("scan_findings", "classification_reason")
    op.drop_column("scan_findings", "base_url")
    op.drop_column("scan_findings", "endpoint_path")
    op.drop_column("scan_findings", "hostname")
    op.drop_column("scan_findings", "api_classification")
