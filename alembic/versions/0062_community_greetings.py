"""Add configurable community welcome, leave and boost messages."""
from alembic import op
import sqlalchemy as sa

revision = "0062_community_greetings"
down_revision = "0061_giveaway_announcement_claim"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("guild_community_settings", sa.Column("welcome_channel_id", sa.BigInteger(), nullable=True))
    op.add_column("guild_community_settings", sa.Column("welcome_message", sa.String(length=1500), nullable=True))
    op.add_column("guild_community_settings", sa.Column("welcome_dm_message", sa.String(length=1500), nullable=True))
    op.add_column("guild_community_settings", sa.Column("welcome_include_bots", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("guild_community_settings", sa.Column("leave_channel_id", sa.BigInteger(), nullable=True))
    op.add_column("guild_community_settings", sa.Column("leave_message", sa.String(length=1500), nullable=True))
    op.add_column("guild_community_settings", sa.Column("boost_channel_id", sa.BigInteger(), nullable=True))
    op.add_column("guild_community_settings", sa.Column("boost_message", sa.String(length=1500), nullable=True))
    op.alter_column("guild_community_settings", "welcome_include_bots", server_default=None)


def downgrade() -> None:
    op.drop_column("guild_community_settings", "boost_message")
    op.drop_column("guild_community_settings", "boost_channel_id")
    op.drop_column("guild_community_settings", "leave_message")
    op.drop_column("guild_community_settings", "leave_channel_id")
    op.drop_column("guild_community_settings", "welcome_include_bots")
    op.drop_column("guild_community_settings", "welcome_dm_message")
    op.drop_column("guild_community_settings", "welcome_message")
    op.drop_column("guild_community_settings", "welcome_channel_id")
