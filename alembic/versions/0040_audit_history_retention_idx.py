"""Index per-guild audit history retention scans."""
from alembic import op

revision = "0040_audit_history_retention_idx"
down_revision = "0039_audit_outbox_lease_order"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_log_entries_guild_created",
        "audit_log_entries",
        ["guild_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_guild_created",
        table_name="audit_log_entries",
    )
