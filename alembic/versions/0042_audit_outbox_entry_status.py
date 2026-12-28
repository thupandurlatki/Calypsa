"""Index audit outbox active-delivery retention guard."""
from alembic import op

revision = "0042_audit_outbox_entry_status"
down_revision = "0041_audit_outbox_retention"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_outbox_entry_status",
        "audit_notification_outbox",
        ["audit_log_entry_id", "status"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_entry_status",
        table_name="audit_notification_outbox",
    )
