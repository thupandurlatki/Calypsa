"""Track in-progress structure recovery attempts."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0029_structure_recovery_started_at"
down_revision = "0028_structure_recovery_requests"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "guild_structure_snapshots",
        sa.Column("recovery_started_at", sa.DateTime(timezone=True), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("guild_structure_snapshots", "recovery_started_at")
