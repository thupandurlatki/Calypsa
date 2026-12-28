"""Index audit attempt outcome aggregation by outbox row."""
from alembic import op

revision = "0048_audit_attempt_outcome"
down_revision = "0047_audit_attempt_recovery"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_attempt_outbox_outcome",
        "audit_notification_attempts",
        ["outbox_id", "outcome"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_attempt_outbox_outcome",
        table_name="audit_notification_attempts",
    )
