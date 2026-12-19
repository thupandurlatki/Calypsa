"""Add persistent guild moderation blacklist."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0012_moderation_blacklist"
down_revision = "0011_giveaways_tickets"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "moderation_blacklist",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column("added_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "user_id", name="uq_moderation_blacklist_guild_user"),
    )
    op.create_index("ix_moderation_blacklist_guild_id", "moderation_blacklist", ["guild_id"])
    op.create_index("ix_moderation_blacklist_user_id", "moderation_blacklist", ["user_id"])

def downgrade() -> None:
    op.drop_index("ix_moderation_blacklist_user_id", table_name="moderation_blacklist")
    op.drop_index("ix_moderation_blacklist_guild_id", table_name="moderation_blacklist")
    op.drop_table("moderation_blacklist")
