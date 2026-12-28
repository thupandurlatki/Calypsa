"""Drop the redundant standalone moderation-case audit index."""
from alembic import op

revision = "0053_audit_case_index_cleanup"
down_revision = "0052_audit_case_history"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_moderation_case_id",
        table_name="audit_log_entries",
    )


def downgrade() -> None:
    op.create_index(
        "ix_audit_log_entries_moderation_case_id",
        "audit_log_entries",
        ["moderation_case_id"],
    )
