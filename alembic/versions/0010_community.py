"""Add persistent community polls, suggestions, reports and AFK statuses."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0010_community"
down_revision = "0009_role_lifecycle"
branch_labels = None
depends_on = None

def upgrade() -> None:
    # Grant poll creation to existing Trusted roles without replacing custom grants.
    op.execute("""
        INSERT INTO role_permissions (role_id, permission)
        SELECT id, 'community.poll' FROM guild_roles WHERE name = 'Trusted'
        ON CONFLICT (role_id, permission) DO NOTHING
    """)
    op.create_table("guild_community_settings",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("suggestion_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("report_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_table("community_polls",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False, unique=True),
        sa.Column("creator_id", sa.BigInteger(), nullable=False),
        sa.Column("question", sa.String(250), nullable=False),
        sa.Column("options", sa.JSON(), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_community_polls_guild_id", "community_polls", ["guild_id"])
    op.create_table("community_suggestions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("author_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("content", sa.String(1500), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("reviewed_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index("ix_community_suggestions_guild_id", "community_suggestions", ["guild_id"])
    op.create_index("ix_community_suggestions_author_id", "community_suggestions", ["author_id"])
    op.create_table("community_reports",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("reporter_id", sa.BigInteger(), nullable=False),
        sa.Column("target_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()))
    op.create_index("ix_community_reports_guild_id", "community_reports", ["guild_id"])
    op.create_index("ix_community_reports_reporter_id", "community_reports", ["reporter_id"])
    op.create_index("ix_community_reports_target_id", "community_reports", ["target_id"])
    op.create_table("member_afk",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("reason", sa.String(200), nullable=False, server_default="AFK"),
        sa.Column("since", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "user_id", name="uq_member_afk_guild_user"))
    op.create_index("ix_member_afk_guild_id", "member_afk", ["guild_id"])
    op.create_index("ix_member_afk_user_id", "member_afk", ["user_id"])

def downgrade() -> None:
    op.drop_index("ix_member_afk_user_id", table_name="member_afk")
    op.drop_index("ix_member_afk_guild_id", table_name="member_afk")
    op.drop_table("member_afk")
    op.drop_index("ix_community_reports_target_id", table_name="community_reports")
    op.drop_index("ix_community_reports_reporter_id", table_name="community_reports")
    op.drop_index("ix_community_reports_guild_id", table_name="community_reports")
    op.drop_table("community_reports")
    op.drop_index("ix_community_suggestions_author_id", table_name="community_suggestions")
    op.drop_index("ix_community_suggestions_guild_id", table_name="community_suggestions")
    op.drop_table("community_suggestions")
    op.drop_index("ix_community_polls_guild_id", table_name="community_polls")
    op.drop_table("community_polls")
    op.drop_table("guild_community_settings")
