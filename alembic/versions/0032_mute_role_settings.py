"""Persist per-guild Discord mute-role configuration."""
from alembic import op
import sqlalchemy as sa

revision = "0032_mute_role_settings"
down_revision = "0031_command_sync_state"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_mute_role_settings",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")),
    )


def downgrade() -> None:
    op.drop_table("guild_mute_role_settings")
