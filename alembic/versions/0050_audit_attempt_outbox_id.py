"""Index recent audit attempt history by outbox row and ID."""
from alembic import op

revision = "0050_audit_attempt_outbox_id"
down_revision = "0049_audit_outbox_guild_order"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_attempt_outbox_id",
        "audit_notification_attempts",
        ["outbox_id", "id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_attempt_outbox_id",
        table_name="audit_notification_attempts",
    )
