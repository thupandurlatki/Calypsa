"""Link moderation audit events to their durable case records."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0024_audit_moderation_case_link"
down_revision = "0023_audit_reliability_alerts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "audit_log_entries",
        sa.Column(
            "moderation_case_id", sa.Integer(),
            sa.ForeignKey("moderation_cases.id", ondelete="SET NULL"), nullable=True,
        ),
    )
    op.create_index(
        "ix_audit_log_entries_moderation_case_id",
        "audit_log_entries", ["moderation_case_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_moderation_case_id", table_name="audit_log_entries"
    )
    op.drop_column("audit_log_entries", "moderation_case_id")
