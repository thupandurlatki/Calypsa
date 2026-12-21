"""Index guild-scoped audit notification processing-age lookups."""
from alembic import op

revision = "0044_audit_outbox_claim_age"
down_revision = "0043_audit_outbox_guild_stats"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_audit_outbox_guild_status_claimed",
        "audit_notification_outbox",
        ["guild_id", "status", "claimed_at"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_audit_outbox_guild_status_claimed",
        table_name="audit_notification_outbox",
    )
