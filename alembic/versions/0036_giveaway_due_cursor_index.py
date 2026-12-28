"""Cover due giveaway keyset ordering with its composite index."""
from alembic import op

revision = "0036_giveaway_due_cursor_index"
down_revision = "0035_ticket_transcript_text"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "ix_community_giveaways_announcement_due",
        table_name="community_giveaways",
    )
    op.create_index(
        "ix_community_giveaways_announcement_due",
        "community_giveaways",
        ["announcement_sent_at", "ends_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_community_giveaways_announcement_due",
        table_name="community_giveaways",
    )
    op.create_index(
        "ix_community_giveaways_announcement_due",
        "community_giveaways",
        ["announcement_sent_at", "ends_at"],
    )
