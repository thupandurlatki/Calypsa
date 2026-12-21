"""Drop standalone audit indexes covered by composite indexes."""
from alembic import op

revision = "0054_audit_index_cleanup"
down_revision = "0053_audit_case_index_cleanup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_audit_log_entries_guild_id", table_name="audit_log_entries")
    op.drop_index(
        "ix_audit_notification_outbox_audit_log_entry_id",
        table_name="audit_notification_outbox",
    )


def downgrade() -> None:
    op.create_index(
        "ix_audit_notification_outbox_audit_log_entry_id",
        "audit_notification_outbox",
        ["audit_log_entry_id"],
    )
    op.create_index(
        "ix_audit_log_entries_guild_id",
        "audit_log_entries",
        ["guild_id"],
    )
