"""Add persistent giveaways and private support tickets."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0011_giveaways_tickets"
down_revision = "0010_community"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table("community_giveaways",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("host_id", sa.BigInteger(), nullable=False),
        sa.Column("prize", sa.String(200), nullable=False),
        sa.Column("winner_count", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("entrants", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("winners", sa.JSON(), nullable=False, server_default="[]"),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_community_giveaways_guild_id", "community_giveaways", ["guild_id"])
    op.create_index("ix_community_giveaways_ends_at", "community_giveaways", ["ends_at"])
    op.create_table("guild_ticket_settings",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("category_id", sa.BigInteger(), nullable=True),
        sa.Column("staff_role_id", sa.BigInteger(), nullable=True),
        sa.Column("transcript_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now(), onupdate=sa.func.now()))
    op.create_table("community_tickets",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("opener_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("closed_by", sa.BigInteger(), nullable=True),
        sa.Column("transcript", sa.String(50000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_community_tickets_guild_id", "community_tickets", ["guild_id"])
    op.create_index("ix_community_tickets_opener_id", "community_tickets", ["opener_id"])

def downgrade() -> None:
    op.drop_index("ix_community_tickets_opener_id", table_name="community_tickets")
    op.drop_index("ix_community_tickets_guild_id", table_name="community_tickets")
    op.drop_table("community_tickets")
    op.drop_table("guild_ticket_settings")
    op.drop_index("ix_community_giveaways_ends_at", table_name="community_giveaways")
    op.drop_index("ix_community_giveaways_guild_id", table_name="community_giveaways")
    op.drop_table("community_giveaways")
