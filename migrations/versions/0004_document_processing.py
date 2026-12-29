"""Add durable document processing attempts and artifact metadata.

Revision ID: 0004_document_processing
Revises: 0003_document_storage_metadata
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0004_document_processing"
down_revision: str | None = "0003_document_storage_metadata"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_processings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_version_id", sa.Uuid(), nullable=False),
        sa.Column("processing_revision", sa.String(length=100), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("artifact_key", sa.String(length=1024), nullable=True),
        sa.Column("chunk_count", sa.Integer(), nullable=True),
        sa.Column("failure_code", sa.String(length=100), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'failed')",
            name="ck_document_processings_status",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_document_processings_attempt_count"),
        sa.CheckConstraint("revision > 0", name="ck_document_processings_revision_positive"),
        sa.CheckConstraint(
            "chunk_count IS NULL OR chunk_count >= 0",
            name="ck_document_processings_chunk_count",
        ),
        sa.ForeignKeyConstraint(
            ["document_version_id"], ["document_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("artifact_key", name="uq_document_processings_artifact_key"),
        sa.UniqueConstraint(
            "document_version_id",
            "processing_revision",
            name="uq_document_processings_revision",
        ),
    )
    op.create_index(
        "ix_document_processings_status_lease",
        "document_processings",
        ["status", "lease_expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_document_processings_status_lease", table_name="document_processings")
    op.drop_table("document_processings")
