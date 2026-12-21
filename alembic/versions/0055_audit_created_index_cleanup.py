"""Drop standalone audit timestamp index covered by guild/time composite."""
from alembic import op

revision = "0055_audit_created_index_cleanup"
down_revision = "0054_audit_index_cleanup"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_created_at",
        table_name="audit_log_entries",
    )


def downgrade() -> None:
    op.create_index(
        "ix_audit_log_entries_created_at",
        "audit_log_entries",
        ["created_at"],
    )
