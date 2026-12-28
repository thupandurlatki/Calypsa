"""Replace event-type-only audit index with guild-scoped cursor index."""
from alembic import op

revision = "0057_audit_guild_event_type"
down_revision = "0056_audit_guild_id_order"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_event_type",
        table_name="audit_log_entries",
    )
    op.create_index(
        "ix_audit_log_entries_guild_event_type_id",
        "audit_log_entries",
        ["guild_id", "event_type", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_guild_event_type_id",
        table_name="audit_log_entries",
    )
    op.create_index(
        "ix_audit_log_entries_event_type",
        "audit_log_entries",
        ["event_type"],
    )
