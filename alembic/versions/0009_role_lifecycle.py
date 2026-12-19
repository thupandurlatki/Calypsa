"""Add autorole, reaction-role and temporary Discord role lifecycle."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0009_role_lifecycle"
down_revision = "0008_security"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table("guild_auto_roles",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_table("reaction_roles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("emoji", sa.String(100), nullable=False),
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "message_id", "emoji", name="uq_reaction_role_mapping"))
    op.create_index("ix_reaction_roles_guild_id", "reaction_roles", ["guild_id"])
    op.create_index("ix_reaction_roles_message_id", "reaction_roles", ["message_id"])
    op.create_table("temporary_discord_roles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("granted_by", sa.BigInteger(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "user_id", "role_id", name="uq_temporary_discord_role"))
    op.create_index("ix_temporary_discord_roles_guild_id", "temporary_discord_roles", ["guild_id"])
    op.create_index("ix_temporary_discord_roles_user_id", "temporary_discord_roles", ["user_id"])
    op.create_index("ix_temporary_discord_roles_expires_at", "temporary_discord_roles", ["expires_at"])

def downgrade() -> None:
    op.drop_index("ix_temporary_discord_roles_expires_at", table_name="temporary_discord_roles")
    op.drop_index("ix_temporary_discord_roles_user_id", table_name="temporary_discord_roles")
    op.drop_index("ix_temporary_discord_roles_guild_id", table_name="temporary_discord_roles")
    op.drop_table("temporary_discord_roles")
    op.drop_index("ix_reaction_roles_message_id", table_name="reaction_roles")
    op.drop_index("ix_reaction_roles_guild_id", table_name="reaction_roles")
    op.drop_table("reaction_roles")
    op.drop_table("guild_auto_roles")
