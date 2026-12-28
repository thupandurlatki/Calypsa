"""Track scheduled message delivery attempts and outcomes."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0019_schedule_delivery_state"
down_revision = "0018_schedule_approvals"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scheduled_jobs", sa.Column("delivery_started_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("scheduled_jobs", sa.Column("delivered_message_id", sa.BigInteger(), nullable=True))
    op.add_column("scheduled_jobs", sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    op.drop_column("scheduled_jobs", "delivered_at")
    op.drop_column("scheduled_jobs", "delivered_message_id")
    op.drop_column("scheduled_jobs", "delivery_started_at")
