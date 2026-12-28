"""Add stable ID ordering to resource-scoped audit history index."""
from alembic import op

revision = "0051_audit_resource_order"
down_revision = "0050_audit_attempt_outbox_id"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_guild_resource_created",
        table_name="audit_log_entries",
    )
    op.create_index(
        "ix_audit_log_entries_guild_resource_created",
        "audit_log_entries",
        ["guild_id", "resource_type", "resource_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_guild_resource_created",
        table_name="audit_log_entries",
    )
    op.create_index(
        "ix_audit_log_entries_guild_resource_created",
        "audit_log_entries",
        ["guild_id", "resource_type", "resource_id", "created_at"],
    )
