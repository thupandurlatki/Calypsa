"""Index audit outbox stale-lease recovery scans."""
from alembic import op

revision = "0038_audit_outbox_lease_index"
down_revision = "0037_audit_outbox_cursor_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_outbox_status_claimed",
        "audit_notification_outbox",
        ["status", "claimed_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_status_claimed",
        table_name="audit_notification_outbox",
    )
