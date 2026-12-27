"""Add onboarding, invite analytics, counters and custom commands."""
from alembic import op
import sqlalchemy as sa

revision = "0062_community_engagement"
down_revision = "0061_giveaway_announcement_claim"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_welcome_settings",
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("join_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("join_message", sa.String(length=1000), nullable=True),
        sa.Column("leave_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("leave_message", sa.String(length=1000), nullable=True),
        sa.Column("boost_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("boost_message", sa.String(length=1000), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("guild_id"),
    )
    op.create_table(
        "guild_invite_tracking_settings",
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("fake_delay_days", sa.Integer(), server_default="7", nullable=False),
        sa.Column("count_rejoins", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("guild_id"),
    )
    op.create_table(
        "tracked_invites",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("inviter_id", sa.BigInteger(), nullable=True),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        sa.Column("uses", sa.Integer(), server_default="0", nullable=False),
        sa.Column("max_uses", sa.Integer(), nullable=True),
        sa.Column("max_age", sa.Integer(), server_default="0", nullable=False),
        sa.Column("temporary", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "code", name="uq_tracked_invites_guild_code"),
    )
    op.create_index("ix_tracked_invites_guild_id", "tracked_invites", ["guild_id"])
    op.create_index("ix_tracked_invites_guild_inviter", "tracked_invites", ["guild_id", "inviter_id"])
    op.create_table(
        "invite_join_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("inviter_id", sa.BigInteger(), nullable=True),
        sa.Column("invite_code", sa.String(length=64), nullable=True),
        sa.Column("join_type", sa.String(length=24), server_default="unknown", nullable=False),
        sa.Column("fake", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("left_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_invite_join_events_guild_id", "invite_join_events", ["guild_id"])
    op.create_index("ix_invite_join_events_user_id", "invite_join_events", ["user_id"])
    op.create_index("ix_invite_join_events_guild_joined", "invite_join_events", ["guild_id", "joined_at", "id"])
    op.create_index("ix_invite_join_events_guild_inviter", "invite_join_events", ["guild_id", "inviter_id", "joined_at"])
    op.create_index("ix_invite_join_events_guild_user_open", "invite_join_events", ["guild_id", "user_id", "left_at"])
    op.create_table(
        "guild_counters",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("metric", sa.String(length=32), nullable=False),
        sa.Column("label_format", sa.String(length=90), server_default="Members: {value}", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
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
        sa.Column("cooldown_seconds", sa.Integer(), server_default="0", nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("guild_id", "trigger", name="uq_guild_custom_commands_guild_trigger"),
    )
    op.create_index("ix_guild_custom_commands_guild_id", "guild_custom_commands", ["guild_id"])
    op.create_index("ix_guild_custom_commands_guild_enabled", "guild_custom_commands", ["guild_id", "enabled"])


def downgrade() -> None:
    op.drop_index("ix_guild_custom_commands_guild_enabled", table_name="guild_custom_commands")
    op.drop_index("ix_guild_custom_commands_guild_id", table_name="guild_custom_commands")
    op.drop_table("guild_custom_commands")
    op.drop_index("ix_guild_counters_guild_enabled", table_name="guild_counters")
    op.drop_index("ix_guild_counters_guild_id", table_name="guild_counters")
    op.drop_table("guild_counters")
    op.drop_index("ix_invite_join_events_guild_user_open", table_name="invite_join_events")
    op.drop_index("ix_invite_join_events_guild_inviter", table_name="invite_join_events")
    op.drop_index("ix_invite_join_events_guild_joined", table_name="invite_join_events")
    op.drop_index("ix_invite_join_events_user_id", table_name="invite_join_events")
    op.drop_index("ix_invite_join_events_guild_id", table_name="invite_join_events")
    op.drop_table("invite_join_events")
    op.drop_index("ix_tracked_invites_guild_inviter", table_name="tracked_invites")
    op.drop_index("ix_tracked_invites_guild_id", table_name="tracked_invites")
    op.drop_table("tracked_invites")
    op.drop_table("guild_invite_tracking_settings")
    op.drop_table("guild_welcome_settings")
