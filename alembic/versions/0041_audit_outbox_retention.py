"""Index terminal audit outbox retention scans."""
from alembic import op

revision = "0041_audit_outbox_retention"
down_revision = "0040_audit_history_retention_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_outbox_status_delivered",
        "audit_notification_outbox",
        ["status", "delivered_at", "id"],
    )
    op.create_index(
        "ix_audit_outbox_status_created",
        "audit_notification_outbox",
        ["status", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_status_created",
        table_name="audit_notification_outbox",
    )
    op.drop_index(
        "ix_audit_outbox_status_delivered",
        table_name="audit_notification_outbox",
    )
