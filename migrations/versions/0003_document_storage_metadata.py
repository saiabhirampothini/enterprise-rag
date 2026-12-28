"""Add object storage metadata to document versions.

Revision ID: 0003_document_storage_metadata
Revises: 0002_document_revision
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003_document_storage_metadata"
down_revision: str | None = "0002_document_revision"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("document_versions", sa.Column("storage_key", sa.String(1024), nullable=True))
    op.add_column("document_versions", sa.Column("content_type", sa.String(255), nullable=True))
    op.add_column("document_versions", sa.Column("file_name", sa.String(512), nullable=True))
    op.add_column("document_versions", sa.Column("size_bytes", sa.Integer(), nullable=True))
    op.create_unique_constraint(
        "uq_document_versions_storage_key", "document_versions", ["storage_key"]
    )
    op.create_check_constraint(
        "ck_document_versions_size",
        "document_versions",
        "size_bytes IS NULL OR size_bytes >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_document_versions_size", "document_versions", type_="check")
    op.drop_constraint("uq_document_versions_storage_key", "document_versions", type_="unique")
    op.drop_column("document_versions", "size_bytes")
    op.drop_column("document_versions", "file_name")
    op.drop_column("document_versions", "content_type")
    op.drop_column("document_versions", "storage_key")
