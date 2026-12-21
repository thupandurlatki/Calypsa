"""Index guild-scoped audit notification status statistics."""
from alembic import op

revision = "0043_audit_outbox_guild_stats"
down_revision = "0042_audit_outbox_entry_status"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_outbox_guild_status_created",
        "audit_notification_outbox",
        ["guild_id", "status", "created_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_guild_status_created",
        table_name="audit_notification_outbox",
    )
