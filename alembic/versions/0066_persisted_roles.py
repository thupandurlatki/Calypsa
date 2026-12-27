"""Add durable persisted role assignments."""
from alembic import op
import sqlalchemy as sa

revision = "0066_persisted_roles"
down_revision = "0065_starboard_channel_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "persisted_discord_roles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "user_id", "role_id", name="uq_persisted_discord_role"),
    )
    op.create_index("ix_persisted_discord_roles_guild_id", "persisted_discord_roles", ["guild_id"])
    op.create_index("ix_persisted_discord_roles_guild_user", "persisted_discord_roles", ["guild_id", "user_id"])
    op.create_index("ix_persisted_discord_roles_role_id", "persisted_discord_roles", ["role_id"])


def downgrade() -> None:
    op.drop_index("ix_persisted_discord_roles_role_id", table_name="persisted_discord_roles")
    op.drop_index("ix_persisted_discord_roles_guild_user", table_name="persisted_discord_roles")
    op.drop_index("ix_persisted_discord_roles_guild_id", table_name="persisted_discord_roles")
    op.drop_table("persisted_discord_roles")
