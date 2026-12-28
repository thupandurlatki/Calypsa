"""Index combined guild-scoped audit actor and target filters."""

from alembic import op

revision = "0059_audit_actor_target_combo"
down_revision = "0058_audit_actor_target"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_log_entries_guild_actor_target_id",
        "audit_log_entries",
        ["guild_id", "actor_id", "target_id", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_guild_actor_target_id",
        table_name="audit_log_entries",
    )
