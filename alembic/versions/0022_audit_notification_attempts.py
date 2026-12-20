"""Persist individual durable audit notification delivery attempts."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0022_audit_notification_attempts"
down_revision = "0021_audit_notification_outbox"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_notification_attempts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("outbox_id", sa.Integer(), sa.ForeignKey("audit_notification_outbox.id", ondelete="CASCADE"), nullable=False),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("outcome", sa.String(length=24), nullable=False, server_default="processing"),
        sa.Column("failure_category", sa.String(length=50), nullable=True),
        sa.Column("retry_delay_seconds", sa.Float(), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_audit_attempt_outbox_started", "audit_notification_attempts", ["outbox_id", "started_at"])
    op.create_index("ix_audit_attempt_outcome_started", "audit_notification_attempts", ["outcome", "started_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_attempt_outcome_started", table_name="audit_notification_attempts")
    op.drop_index("ix_audit_attempt_outbox_started", table_name="audit_notification_attempts")
    op.drop_table("audit_notification_attempts")
