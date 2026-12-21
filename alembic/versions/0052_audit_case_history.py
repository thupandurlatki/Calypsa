"""Index moderation-case audit history by case and creation order."""
from alembic import op

revision = "0052_audit_case_history"
down_revision = "0051_audit_resource_order"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_log_entries_case_created",
        "audit_log_entries",
        ["moderation_case_id", "created_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_log_entries_case_created",
        table_name="audit_log_entries",
    )
