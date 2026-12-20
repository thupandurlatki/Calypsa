"""Add per-guild audit history retention policy."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0025_audit_history_retention"
down_revision = "0024_audit_moderation_case_link"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "guild_audit_settings",
        sa.Column("audit_history_retention_days", sa.Integer(), nullable=False, server_default="365"),
    )


def downgrade() -> None:
    op.drop_column("guild_audit_settings", "audit_history_retention_days")
