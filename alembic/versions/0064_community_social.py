"""Add ServerStats, custom commands, starboard and sticky community tools."""
from alembic import op
import sqlalchemy as sa

revision = "0064_community_social"
down_revision = "0063_invite_tracker"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_counters",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("metric", sa.String(length=32), nullable=False),
        sa.Column("label_format", sa.String(length=90), nullable=False, server_default="{metric}: {value}"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "channel_id", "metric", name="uq_guild_counters_guild_channel_metric"),
    )
    op.create_index("ix_guild_counters_guild_id", "guild_counters", ["guild_id"])
    op.create_index("ix_guild_counters_guild_enabled", "guild_counters", ["guild_id", "enabled"])

    op.create_table(
        "guild_custom_commands",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("trigger", sa.String(length=64), nullable=False),
        sa.Column("response", sa.String(length=2000), nullable=False),
        sa.Column("cooldown_seconds", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "trigger", name="uq_guild_custom_commands_guild_trigger"),
    )
    op.create_index("ix_guild_custom_commands_guild_id", "guild_custom_commands", ["guild_id"])
    op.create_index("ix_guild_custom_commands_guild_enabled", "guild_custom_commands", ["guild_id", "enabled"])

    op.create_table(
        "guild_starboard_settings",
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        sa.Column("emoji", sa.String(length=16), nullable=False, server_default="⭐"),
        sa.Column("threshold", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="false"),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("guild_id"),
    )

    op.create_index("ix_guild_starboard_settings_channel_id", "guild_starboard_settings", ["channel_id"])

    op.create_table(
        "starboard_entries",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("starboard_message_id", sa.BigInteger(), nullable=True),
        sa.Column("reaction_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "message_id", name="uq_starboard_entries_guild_message"),
    )
    op.create_index("ix_starboard_entries_guild_id", "starboard_entries", ["guild_id"])
    op.create_index("ix_starboard_entries_guild_channel", "starboard_entries", ["guild_id", "channel_id"])

    op.create_table(
        "guild_sticky_messages",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("content", sa.String(length=2000), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="true"),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("last_posted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "channel_id", name="uq_guild_sticky_messages_guild_channel"),
    )
    op.create_index("ix_guild_sticky_messages_guild_id", "guild_sticky_messages", ["guild_id"])
    op.create_index("ix_guild_sticky_messages_guild_enabled", "guild_sticky_messages", ["guild_id", "enabled"])


def downgrade() -> None:
    op.drop_index("ix_guild_sticky_messages_guild_enabled", table_name="guild_sticky_messages")
    op.drop_index("ix_guild_sticky_messages_guild_id", table_name="guild_sticky_messages")
    op.drop_table("guild_sticky_messages")
    op.drop_index("ix_starboard_entries_guild_channel", table_name="starboard_entries")
    op.drop_index("ix_starboard_entries_guild_id", table_name="starboard_entries")
    op.drop_table("starboard_entries")
    op.drop_index("ix_guild_starboard_settings_channel_id", table_name="guild_starboard_settings")
    op.drop_table("guild_starboard_settings")
    op.drop_index("ix_guild_custom_commands_guild_enabled", table_name="guild_custom_commands")
    op.drop_index("ix_guild_custom_commands_guild_id", table_name="guild_custom_commands")
    op.drop_table("guild_custom_commands")
    op.drop_index("ix_guild_counters_guild_enabled", table_name="guild_counters")
    op.drop_index("ix_guild_counters_guild_id", table_name="guild_counters")
    op.drop_table("guild_counters")
