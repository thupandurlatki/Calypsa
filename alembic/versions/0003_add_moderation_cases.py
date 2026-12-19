"""Add durable moderation cases and per-guild case counters."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0003_moderation"
down_revision = "0002_rbac"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_case_counters",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("last_case_number", sa.Integer(), nullable=False, server_default="0"),
    )
    op.create_table(
        "moderation_cases",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("case_number", sa.Integer(), nullable=False),
        sa.Column("target_user_id", sa.BigInteger(), nullable=False),
        sa.Column("moderator_user_id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("reason", sa.String(1000), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("duration_seconds", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "case_number", name="uq_moderation_cases_guild_case"),
    )
    op.create_index("ix_moderation_cases_guild_id", "moderation_cases", ["guild_id"])
    op.create_index("ix_moderation_cases_target_user_id", "moderation_cases", ["target_user_id"])


def downgrade() -> None:
    op.drop_index("ix_moderation_cases_target_user_id", table_name="moderation_cases")
    op.drop_index("ix_moderation_cases_guild_id", table_name="moderation_cases")
    op.drop_table("moderation_cases")
    op.drop_table("guild_case_counters")
