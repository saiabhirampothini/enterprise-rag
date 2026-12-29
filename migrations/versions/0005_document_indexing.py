"""Track model-specific indexing status and counts.

Revision ID: 0005_document_indexing
Revises: 0004_document_processing
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005_document_indexing"
down_revision: str | None = "0004_document_processing"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "document_indexings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("document_version_id", sa.Uuid(), nullable=False),
        sa.Column("processing_revision", sa.String(100), nullable=False),
        sa.Column("model_identifier", sa.String(300), nullable=False),
        sa.Column("model_revision", sa.String(200), nullable=False),
        sa.Column("index_name", sa.String(200), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("attempt_count", sa.Integer(), nullable=False),
        sa.Column("indexed_chunk_count", sa.Integer(), nullable=False),
        sa.Column("failed_chunk_count", sa.Integer(), nullable=False),
        sa.Column("failure_code", sa.String(100), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'processing', 'completed', 'failed', 'superseded')",
            name="ck_document_indexings_status",
        ),
        sa.CheckConstraint("attempt_count >= 0", name="ck_document_indexings_attempt_count"),
        sa.CheckConstraint("indexed_chunk_count >= 0", name="ck_document_indexings_indexed_count"),
        sa.CheckConstraint("failed_chunk_count >= 0", name="ck_document_indexings_failed_count"),
        sa.CheckConstraint("revision > 0", name="ck_document_indexings_revision_positive"),
        sa.ForeignKeyConstraint(
            ["document_version_id"], ["document_versions.id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "document_version_id",
            "processing_revision",
            "model_identifier",
            "model_revision",
            name="uq_document_indexings_model_revision",
        ),
    )
    op.create_index(
        "ix_document_indexings_status_updated", "document_indexings", ["status", "updated_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_document_indexings_status_updated", table_name="document_indexings")
    op.drop_table("document_indexings")
