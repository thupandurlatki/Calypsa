"""Add durable closure metadata and frozen totals to community polls."""

from alembic import op
import sqlalchemy as sa


revision = "0071_community_poll_closure"
down_revision = "0070_community_report_resolution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("community_polls", sa.Column("closed_by", sa.BigInteger(), nullable=True))
    op.add_column("community_polls", sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("community_polls", sa.Column("final_results", sa.JSON(), nullable=True))


def downgrade() -> None:
    """Drop closure metadata; this discards frozen poll-result history."""
    op.drop_column("community_polls", "final_results")
    op.drop_column("community_polls", "closed_at")
    op.drop_column("community_polls", "closed_by")
