"""Add actor and timestamp metadata to resolved community reports."""

from alembic import op
import sqlalchemy as sa


revision = "0070_community_report_resolution"
down_revision = "0069_member_role_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "community_reports",
        sa.Column("resolved_by", sa.BigInteger(), nullable=True),
    )
    op.add_column(
        "community_reports",
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    """Drop resolver metadata; this discards report-resolution history."""
    op.drop_column("community_reports", "resolved_at")
    op.drop_column("community_reports", "resolved_by")
