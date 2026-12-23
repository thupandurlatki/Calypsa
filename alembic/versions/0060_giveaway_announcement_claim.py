"""Add durable leases for giveaway result announcements."""

from alembic import op
import sqlalchemy as sa

revision = "0060_giveaway_announcement_claim"
down_revision = "0059_audit_actor_target_combo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "community_giveaways",
        sa.Column("announcement_claim_token", sa.String(length=64), nullable=True),
    )
    op.add_column(
        "community_giveaways",
        sa.Column("announcement_claimed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_community_giveaways_announcement_claim_due",
        "community_giveaways",
        ["announcement_sent_at", "announcement_claimed_at", "ends_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_community_giveaways_announcement_claim_due",
        table_name="community_giveaways",
    )
    op.drop_column("community_giveaways", "announcement_claimed_at")
    op.drop_column("community_giveaways", "announcement_claim_token")
