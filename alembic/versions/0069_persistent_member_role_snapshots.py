"""Add opt-in persistent Discord member role snapshots."""
from alembic import op
import sqlalchemy as sa


revision = "0069_persistent_member_role_snapshots"
down_revision = "0068_lockdown_slowmode_backups"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_persistent_role_settings",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "persistent_discord_role_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role_ids", sa.JSON(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("restored_at", sa.DateTime(timezone=True), nullable=True),
        sa.UniqueConstraint(
            "guild_id", "user_id",
            name="uq_persistent_discord_role_snapshot_guild_user",
        ),
    )


def downgrade() -> None:
    op.drop_table("persistent_discord_role_snapshots")
    op.drop_table("guild_persistent_role_settings")
