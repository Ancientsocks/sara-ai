"""Extracted document text for files.

Revision ID: 0004_document_text
Revises: 0003_projects
Create Date: 2026-12-07
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0004_document_text"
down_revision = "0003_projects"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("files") as batch:
        batch.add_column(sa.Column("extracted_text", sa.Text(), nullable=True))
        batch.add_column(sa.Column("extraction_message", sa.String(length=255), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("files") as batch:
        batch.drop_column("extraction_message")
        batch.drop_column("extracted_text")
