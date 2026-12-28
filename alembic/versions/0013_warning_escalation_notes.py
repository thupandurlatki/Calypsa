"""Add warning escalation policies and moderation case notes."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0013_warning_escalation_notes"
revision_down = "0012_moderation_blacklist"
down_revision = revision_down
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "guild_warning_policies",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("threshold", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("window_seconds", sa.Integer(), nullable=False, server_default="2592000"),
        sa.Column("timeout_seconds", sa.Integer(), nullable=False, server_default="3600"),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "moderation_case_notes",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("case_number", sa.Integer(), nullable=False),
        sa.Column("author_user_id", sa.BigInteger(), nullable=False),
        sa.Column("note", sa.String(length=1000), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_moderation_case_notes_guild_id", "moderation_case_notes", ["guild_id"])
    op.create_index("ix_moderation_case_notes_case_number", "moderation_case_notes", ["case_number"])

def downgrade() -> None:
    op.drop_index("ix_moderation_case_notes_case_number", table_name="moderation_case_notes")
    op.drop_index("ix_moderation_case_notes_guild_id", table_name="moderation_case_notes")
    op.drop_table("moderation_case_notes")
    op.drop_table("guild_warning_policies")
