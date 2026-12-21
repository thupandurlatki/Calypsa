"""Cover audit outbox claim ordering with its composite index."""
from alembic import op

revision = "0037_audit_outbox_cursor_index"
down_revision = "0036_giveaway_due_cursor_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_status_available",
        table_name="audit_notification_outbox",
    )
    op.create_index(
        "ix_audit_outbox_status_available",
        "audit_notification_outbox",
        ["status", "available_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_status_available",
        table_name="audit_notification_outbox",
    )
    op.create_index(
        "ix_audit_outbox_status_available",
        "audit_notification_outbox",
        ["status", "available_at"],
    )
