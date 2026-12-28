"""Index latest unfinished audit attempts for stale lease recovery."""
from alembic import op

revision = "0047_audit_attempt_recovery"
down_revision = "0046_audit_attempt_finish_idx"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_attempt_outbox_finished_id",
        "audit_notification_attempts",
        ["outbox_id", "finished_at", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_attempt_outbox_finished_id",
        table_name="audit_notification_attempts",
    )
