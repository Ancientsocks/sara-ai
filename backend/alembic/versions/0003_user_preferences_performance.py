"""User preferences and model performance tracking.

Revision ID: 0003_user_preferences_performance
Revises: 0002_model_verification
Create Date: 2026-12-02
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

from core.database import GUID

revision = "0003_user_preferences_performance"
down_revision = "0002_model_verification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_preferences",
        sa.Column("user_id", GUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("usage_mode", sa.String(length=32), nullable=False, server_default="balanced"),
        sa.Column("preferred_providers", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        sa.Column("max_cost_per_task_usd", sa.Float()),
        sa.Column("max_monthly_cost_usd", sa.Float()),
        sa.Column("paid_approval_required", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("auto_fallback", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("preferred_coding_model", sa.String(length=255)),
        sa.Column("preferred_reasoning_model", sa.String(length=255)),
        sa.Column("preferred_fast_model", sa.String(length=255)),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "model_performance",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("user_id", GUID(), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model_id", sa.String(length=255), nullable=False),
        sa.Column("task_type", sa.String(length=32), nullable=False, server_default="general"),
        sa.Column("success", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("build_success", sa.Boolean()),
        sa.Column("test_success", sa.Boolean()),
        sa.Column("latency_ms", sa.Integer()),
        sa.Column("cost_usd", sa.Float()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_model_performance_user_model", "model_performance", ["user_id", "provider", "model_id"])


def downgrade() -> None:
    op.drop_index("ix_model_performance_user_model", table_name="model_performance")
    op.drop_table("model_performance")
    op.drop_table("user_preferences")