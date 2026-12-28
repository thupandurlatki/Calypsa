"""Prevent duplicate open tickets for the same guild member."""
from alembic import op
import sqlalchemy as sa

revision = "0034_open_ticket_unique"
down_revision = "0033_giveaway_announcement_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "uq_community_tickets_open_guild_opener",
        "community_tickets",
        ["guild_id", "opener_id"],
        unique=True,
        postgresql_where=sa.text("status = 'open'"),
        sqlite_where=sa.text("status = 'open'"),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_community_tickets_open_guild_opener",
        table_name="community_tickets",
    )
