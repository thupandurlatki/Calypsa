"""Add reviewer metadata for scheduled automation approvals."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0018_schedule_approvals"
down_revision = "0017_scheduled_jobs"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scheduled_jobs", sa.Column("reviewed_by", sa.BigInteger(), nullable=True))
    op.add_column("scheduled_jobs", sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("scheduled_jobs", sa.Column("review_note", sa.String(length=500), nullable=True))


def downgrade() -> None:
    op.drop_column("scheduled_jobs", "review_note")
    op.drop_column("scheduled_jobs", "reviewed_at")
    op.drop_column("scheduled_jobs", "reviewed_by")
