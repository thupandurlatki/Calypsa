"""Add persistent interactive support-ticket panels."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0072_ticket_panels"
down_revision = "0071_community_poll_closure"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "community_ticket_panels",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("message_id", name="uq_community_ticket_panels_message_id"),
    )
    op.create_index("ix_community_ticket_panels_guild_id", "community_ticket_panels", ["guild_id"])


def downgrade() -> None:
    op.drop_index("ix_community_ticket_panels_guild_id", table_name="community_ticket_panels")
    op.drop_table("community_ticket_panels")
