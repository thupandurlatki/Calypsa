"""Index guild-scoped audit notification failure categories."""
from alembic import op

revision = "0045_audit_outbox_failure_cat"
down_revision = "0044_audit_outbox_claim_age"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_outbox_guild_status_failure",
        "audit_notification_outbox",
        ["guild_id", "status", "last_failure_category"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_guild_status_failure",
        table_name="audit_notification_outbox",
    )
