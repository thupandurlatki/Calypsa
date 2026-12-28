"""Add anti-raid, anti-nuke and honeypot security records."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0008_security"
down_revision = "0007_quarantine"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_security_settings",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("raid_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("raid_join_threshold", sa.Integer(), nullable=False, server_default="8"),
        sa.Column("raid_window_seconds", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("anti_nuke_enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("nuke_action_threshold", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("nuke_window_seconds", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("honeypot_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("alert_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "security_allowlist",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "user_id", name="uq_security_allowlist_guild_user"),
    )
    op.create_index("ix_security_allowlist_guild_id", "security_allowlist", ["guild_id"])
    op.create_index("ix_security_allowlist_user_id", "security_allowlist", ["user_id"])
    op.create_table(
        "security_incidents",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(40), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=True),
        sa.Column("target_id", sa.BigInteger(), nullable=True),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_security_incidents_guild_id", "security_incidents", ["guild_id"])
    op.create_index("ix_security_incidents_event_type", "security_incidents", ["event_type"])
    op.create_index("ix_security_incidents_created_at", "security_incidents", ["created_at"])


def downgrade() -> None:
    op.drop_index("ix_security_incidents_created_at", table_name="security_incidents")
    op.drop_index("ix_security_incidents_event_type", table_name="security_incidents")
    op.drop_index("ix_security_incidents_guild_id", table_name="security_incidents")
    op.drop_table("security_incidents")
    op.drop_index("ix_security_allowlist_user_id", table_name="security_allowlist")
    op.drop_index("ix_security_allowlist_guild_id", table_name="security_allowlist")
    op.drop_table("security_allowlist")
    op.drop_table("guild_security_settings")
