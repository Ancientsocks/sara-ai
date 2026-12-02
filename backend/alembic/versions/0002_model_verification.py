"""Per-model inference verification.

A discovered model starts as ``unverified``; only a real completion marks it
``available`` and only a failed real completion marks it ``unavailable``.

Revision ID: 0002_model_verification
Revises: 0001_initial
Create Date: 2026-12-02
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_model_verification"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("provider_models") as batch:
        batch.add_column(
            sa.Column(
                "verification_status",
                sa.String(length=16),
                nullable=False,
                server_default="unverified",
            )
        )
        batch.add_column(sa.Column("last_verified_at", sa.DateTime(timezone=True)))
        batch.add_column(sa.Column("verification_message", sa.Text()))


def downgrade() -> None:
    with op.batch_alter_table("provider_models") as batch:
        batch.drop_column("verification_message")
        batch.drop_column("last_verified_at")
        batch.drop_column("verification_status")
