"""Add optimistic concurrency revision to documents."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_document_revision"
down_revision: str | None = "0001_initial"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "documents",
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
    )
    op.create_check_constraint("ck_documents_positive_revision", "documents", "revision > 0")


def downgrade() -> None:
    op.drop_constraint("ck_documents_positive_revision", "documents", type_="check")
    op.drop_column("documents", "revision")
