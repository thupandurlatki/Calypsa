"""Add immutable guild configuration backups."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0015_guild_backups"
down_revision = "0014_automod_action_policies"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "guild_backups",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("backup_id", sa.String(length=36), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("checksum", sa.String(length=64), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "backup_id", name="uq_guild_backups_guild_backup"),
    )
    op.create_index("ix_guild_backups_guild_id", "guild_backups", ["guild_id"])

def downgrade() -> None:
    op.drop_index("ix_guild_backups_guild_id", table_name="guild_backups")
    op.drop_table("guild_backups")
