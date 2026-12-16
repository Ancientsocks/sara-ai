"""Document intelligence: page-aware extraction metadata and chunk vectors.

Revision ID: 0006_document_chunks
Revises: 0005_public_platform
Create Date: 2026-12-16
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

from core.database import GUID

revision = "0006_document_chunks"
down_revision = "0005_public_platform"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("files") as batch:
        batch.add_column(sa.Column("extraction_method", sa.String(length=64), nullable=True))
        batch.add_column(sa.Column("page_count", sa.Integer(), nullable=True))

    op.create_table(
        "document_chunks",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("file_id", GUID(), sa.ForeignKey("files.id", ondelete="CASCADE"), nullable=False),
        sa.Column("owner_id", GUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("chunk_index", sa.Integer(), nullable=False),
        sa.Column("page_number", sa.Integer(), nullable=True),
        sa.Column("section", sa.String(length=255), nullable=True),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("embedding", sa.JSON(), nullable=True),
        sa.Column("embedding_model", sa.String(length=80), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("file_id", "chunk_index", name="uq_document_chunks_file_chunk"),
    )
    op.create_index("ix_document_chunks_file_id", "document_chunks", ["file_id"])
    op.create_index("ix_document_chunks_owner_id", "document_chunks", ["owner_id"])


def downgrade() -> None:
    op.drop_index("ix_document_chunks_owner_id", table_name="document_chunks")
    op.drop_index("ix_document_chunks_file_id", table_name="document_chunks")
    op.drop_table("document_chunks")
    with op.batch_alter_table("files") as batch:
        batch.drop_column("page_count")
        batch.drop_column("extraction_method")
