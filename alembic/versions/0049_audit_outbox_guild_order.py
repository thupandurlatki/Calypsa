"""Add stable ID ordering to guild-scoped audit outbox statistics index."""
from alembic import op

revision = "0049_audit_outbox_guild_order"
down_revision = "0048_audit_attempt_outcome"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_guild_status_created",
        table_name="audit_notification_outbox",
    )
    op.create_index(
        "ix_audit_outbox_guild_status_created",
        "audit_notification_outbox",
        ["guild_id", "status", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_guild_status_created",
        table_name="audit_notification_outbox",
    )
    op.create_index(
        "ix_audit_outbox_guild_status_created",
        "audit_notification_outbox",
        ["guild_id", "status", "created_at"],
    )
