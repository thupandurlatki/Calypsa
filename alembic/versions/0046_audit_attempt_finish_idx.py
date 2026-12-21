"""Index exact audit notification attempt completion lookups."""
from alembic import op

revision = "0046_audit_attempt_finish_idx"
down_revision = "0045_audit_outbox_failure_cat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_attempt_outbox_number_finished",
        "audit_notification_attempts",
        ["outbox_id", "attempt_number", "finished_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_attempt_outbox_number_finished",
        table_name="audit_notification_attempts",
    )
