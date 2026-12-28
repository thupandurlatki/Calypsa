"""Add durable guild invite snapshots and member attribution records."""
from alembic import op
import sqlalchemy as sa

revision = "0063_invite_tracker"
down_revision = "0062_community_greetings"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_invite_snapshots",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("code", sa.String(length=32), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        sa.Column("inviter_id", sa.BigInteger(), nullable=True),
        sa.Column("uses", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_uses", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("max_age", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("temporary", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "code", name="uq_guild_invite_snapshots_guild_code"),
    )
    op.create_table(
        "guild_member_invite_attributions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("member_id", sa.BigInteger(), nullable=False),
        sa.Column("inviter_id", sa.BigInteger(), nullable=True),
        sa.Column("invite_code", sa.String(length=32), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False, server_default="unknown"),
        sa.Column("account_created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "member_id", name="uq_guild_member_invite_attribution"),
    )
    op.create_index(
        "ix_guild_member_invite_attributions_recent",
        "guild_member_invite_attributions",
        ["guild_id", "joined_at", "id"],
    )


def downgrade() -> None:
    op.drop_index("ix_guild_member_invite_attributions_recent", table_name="guild_member_invite_attributions")
    op.drop_table("guild_member_invite_attributions")
    op.drop_table("guild_invite_snapshots")
