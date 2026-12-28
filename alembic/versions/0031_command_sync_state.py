"""Persist successful Discord application-command synchronization hashes."""
from alembic import op
import sqlalchemy as sa

revision = "0031_command_sync_state"
down_revision = "0030_dashboard_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "discord_command_sync_states",
        sa.Column("scope", sa.String(length=80), primary_key=True),
        sa.Column("command_hash", sa.String(length=64), nullable=False),
        sa.Column("synced_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


def downgrade() -> None:
    op.drop_table("discord_command_sync_states")
