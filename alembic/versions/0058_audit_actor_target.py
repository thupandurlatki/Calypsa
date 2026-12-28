"""Index guild-scoped audit actor and target filters with ID cursor order."""
from alembic import op

revision = "0058_audit_actor_target"
down_revision = "0057_audit_guild_event_type"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_log_entries_guild_actor_id",
        "audit_log_entries",
        ["guild_id", "actor_id", "id"],
    )
    op.create_index(
        "ix_audit_log_entries_guild_target_id",
        "audit_log_entries",
        ["guild_id", "target_id", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_guild_target_id",
        table_name="audit_log_entries",
    )
    op.drop_index(
        "ix_audit_log_entries_guild_actor_id",
        table_name="audit_log_entries",
    )
