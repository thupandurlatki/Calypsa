"""Record privileged resolution of ambiguous scheduled deliveries."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0020_schedule_delivery_resolution"
down_revision = "0019_schedule_delivery_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("scheduled_jobs", sa.Column("delivery_resolved_by", sa.BigInteger(), nullable=True))
    op.add_column("scheduled_jobs", sa.Column("delivery_resolved_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("scheduled_jobs", sa.Column("delivery_resolution", sa.String(length=20), nullable=True))
    op.add_column("scheduled_jobs", sa.Column("delivery_resolution_note", sa.String(length=500), nullable=True))


def downgrade() -> None:
    op.drop_column("scheduled_jobs", "delivery_resolution_note")
    op.drop_column("scheduled_jobs", "delivery_resolution")
    op.drop_column("scheduled_jobs", "delivery_resolved_at")
    op.drop_column("scheduled_jobs", "delivery_resolved_by")
