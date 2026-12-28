"""Create durable audit notification outbox."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0021_audit_notification_outbox"
down_revision = "0020_delivery_resolution"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "audit_notification_outbox",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column(
            "audit_log_entry_id", sa.Integer(),
            sa.ForeignKey("audit_log_entries.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_failure_category", sa.String(length=50), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_audit_notification_outbox_audit_log_entry_id", "audit_notification_outbox", ["audit_log_entry_id"])
    op.create_index("ix_audit_outbox_status_available", "audit_notification_outbox", ["status", "available_at"])
    op.create_index("ix_audit_outbox_guild_created", "audit_notification_outbox", ["guild_id", "created_at"])


def downgrade() -> None:
    op.drop_index("ix_audit_outbox_guild_created", table_name="audit_notification_outbox")
    op.drop_index("ix_audit_outbox_status_available", table_name="audit_notification_outbox")
    op.drop_index("ix_audit_notification_outbox_audit_log_entry_id", table_name="audit_notification_outbox")
    op.drop_table("audit_notification_outbox")
