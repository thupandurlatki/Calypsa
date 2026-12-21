"""Index dashboard audit listing by guild and descending ID cursor."""
from alembic import op

revision = "0056_audit_guild_id_order"
down_revision = "0055_audit_created_index_cleanup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_log_entries_guild_id_order",
        "audit_log_entries",
        ["guild_id", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_guild_id_order",
        table_name="audit_log_entries",
    )
