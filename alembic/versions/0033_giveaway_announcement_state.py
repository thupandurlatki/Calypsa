"""Persist retry state for giveaway result announcements."""
from alembic import op
import sqlalchemy as sa

revision = "0033_giveaway_announcement_state"
down_revision = "0032_mute_role_settings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "community_giveaways",
        sa.Column("announcement_sent_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_community_giveaways_announcement_due",
        "community_giveaways",
        ["announcement_sent_at", "ends_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_community_giveaways_announcement_due",
        table_name="community_giveaways",
    )
    op.drop_column("community_giveaways", "announcement_sent_at")
