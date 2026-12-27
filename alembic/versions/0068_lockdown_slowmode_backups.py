"""Persist original channel slowmode values for reversible global lockdown."""
from alembic import op
import sqlalchemy as sa

revision = "0068_lockdown_slowmode_backups"
down_revision = "0067_persisted_roles_guild_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "channel_lockdown_slowmode_states",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("original_slowmode_delay", sa.Integer(), nullable=False),
        sa.Column("original_default_thread_slowmode_delay", sa.Integer(), nullable=True),
        sa.Column("locked_by", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="active", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "guild_id", "channel_id",
            name="uq_channel_lockdown_slowmode_guild_channel",
        ),
    )
    op.create_index(
        "ix_channel_lockdown_slowmode_states_guild_id",
        "channel_lockdown_slowmode_states",
        ["guild_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_channel_lockdown_slowmode_states_guild_id",
        table_name="channel_lockdown_slowmode_states",
    )
    op.drop_table("channel_lockdown_slowmode_states")
