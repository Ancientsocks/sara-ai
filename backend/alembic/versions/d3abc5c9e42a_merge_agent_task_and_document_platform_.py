"""Merge agent task and document platform branches

Revision ID: d3abc5c9e42a
Revises: 0004_agent_tasks, 0006_document_chunks
Create Date: 2026-12-16 19:28:40.805705
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = 'd3abc5c9e42a'
down_revision = ('0004_agent_tasks', '0006_document_chunks')
branch_labels = None
depends_on = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
