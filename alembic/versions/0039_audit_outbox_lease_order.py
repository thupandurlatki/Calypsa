"""Match deterministic ordering for stale audit outbox lease recovery."""
from alembic import op

revision = "0039_audit_outbox_lease_order"
down_revision = "0038_audit_outbox_lease_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_status_claimed",
        table_name="audit_notification_outbox",
    )
    op.create_index(
        "ix_audit_outbox_status_claimed",
        "audit_notification_outbox",
        ["status", "claimed_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_status_claimed",
        table_name="audit_notification_outbox",
    )
    op.create_index(
        "ix_audit_outbox_status_claimed",
        "audit_notification_outbox",
        ["status", "claimed_at"],
    )
