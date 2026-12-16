"""Public multi-user platform: Google identities, per-user providers, OAuth state.

Revision ID: 0005_public_platform
Revises: 0004_document_text
Create Date: 2026-12-15
"""

from __future__ import annotations

from alembic import op
import sqlalchemy as sa

from core.database import GUID

revision = "0005_public_platform"
down_revision = "0004_document_text"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.add_column(sa.Column("google_sub", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("name", sa.String(length=255), nullable=True))
        batch.add_column(sa.Column("picture_url", sa.String(length=1024), nullable=True))
        batch.add_column(
            sa.Column("auth_provider", sa.String(length=32), nullable=False, server_default="password")
        )
        batch.add_column(
            sa.Column("has_password", sa.Boolean(), nullable=False, server_default=sa.true())
        )
        batch.create_index("ix_users_google_sub", ["google_sub"], unique=True)

    op.create_table(
        "oauth_states",
        sa.Column("id", GUID(), primary_key=True),
        sa.Column("state_hash", sa.String(length=128), nullable=False),
        sa.Column("nonce", sa.String(length=128), nullable=False),
        sa.Column("code_verifier", sa.String(length=128), nullable=False),
        sa.Column("redirect_to", sa.String(length=1024), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_oauth_states_state_hash", "oauth_states", ["state_hash"], unique=True)

    with op.batch_alter_table("providers") as batch:
        batch.add_column(sa.Column("owner_id", GUID(), nullable=True))
        batch.create_foreign_key(
            "fk_providers_owner_id_users", "users", ["owner_id"], ["id"], ondelete="CASCADE"
        )
        batch.create_index("ix_providers_owner_id", ["owner_id"])

    # Provider names become unique per owner instead of globally unique.
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    indexes = {index["name"] for index in inspector.get_indexes("providers")}
    if "ix_providers_name" in indexes:
        op.drop_index("ix_providers_name", table_name="providers")
    op.create_index("ix_providers_name", "providers", ["name"])
    with op.batch_alter_table("providers") as batch:
        batch.create_unique_constraint("uq_providers_owner_name", ["owner_id", "name"])

    # Existing connections were managed by the first administrator. Assign them
    # to that account so nothing is lost and no other user inherits them.
    connection = bind
    has_owner = sa.inspect(connection).get_columns("providers")
    if any(column["name"] == "owner_id" for column in has_owner):
        admin_id = connection.execute(
            sa.text(
                "SELECT id FROM users WHERE is_admin = :is_admin ORDER BY created_at ASC LIMIT 1"
            ),
            {"is_admin": True},
        ).scalar()
        if admin_id is not None:
            connection.execute(
                sa.text("UPDATE providers SET owner_id = :owner WHERE owner_id IS NULL"),
                {"owner": admin_id},
            )


def downgrade() -> None:
    with op.batch_alter_table("providers") as batch:
        batch.drop_constraint("uq_providers_owner_name", type_="unique")
    op.drop_index("ix_providers_name", table_name="providers")
    op.create_index("ix_providers_name", "providers", ["name"], unique=True)
    with op.batch_alter_table("providers") as batch:
        batch.drop_index("ix_providers_owner_id")
        batch.drop_constraint("fk_providers_owner_id_users", type_="foreignkey")
        batch.drop_column("owner_id")

    op.drop_index("ix_oauth_states_state_hash", table_name="oauth_states")
    op.drop_table("oauth_states")

    with op.batch_alter_table("users") as batch:
        batch.drop_index("ix_users_google_sub")
        batch.drop_column("has_password")
        batch.drop_column("auth_provider")
        batch.drop_column("picture_url")
        batch.drop_column("name")
        batch.drop_column("google_sub")
