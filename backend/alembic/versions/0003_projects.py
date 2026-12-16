"""Projects (ChatGPT-style workspaces).

Revision ID: 0003_projects
Revises: 0002_model_verification
Create Date: 2026-12-07
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

from core.database import GUID

revision = "0003_projects"
down_revision = "0002_model_verification"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "projects",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("owner_id", GUID(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=False, server_default=""),
        sa.Column("instructions", sa.Text(), nullable=False, server_default=""),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_projects_owner_id", "projects", ["owner_id"])
    op.create_index("ix_projects_owner_updated", "projects", ["owner_id", "updated_at"])

    for table in ("conversations", "files", "agents"):
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("project_id", GUID(), nullable=True))
            batch.create_foreign_key(
                f"fk_{table}_project_id_projects",
                "projects",
                ["project_id"],
                ["id"],
                ondelete="SET NULL",
            )
            batch.create_index(f"ix_{table}_project_id", ["project_id"])


def downgrade() -> None:
    for table in ("agents", "files", "conversations"):
        with op.batch_alter_table(table) as batch:
            batch.drop_index(f"ix_{table}_project_id")
            batch.drop_constraint(f"fk_{table}_project_id_projects", type_="foreignkey")
            batch.drop_column("project_id")

    op.drop_index("ix_projects_owner_updated", table_name="projects")
    op.drop_index("ix_projects_owner_id", table_name="projects")
    op.drop_table("projects")
