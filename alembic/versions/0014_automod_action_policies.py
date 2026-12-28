"""Add configurable per-rule AutoMod punishment actions."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0014_automod_action_policies"
down_revision = "0013_warning_escalation_notes"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "automod_action_policies",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("rule_type", sa.String(length=30), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False, server_default="delete"),
        sa.Column("timeout_seconds", sa.Integer(), nullable=True),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "rule_type", name="uq_automod_action_policy_guild_rule"),
    )
    op.create_index("ix_automod_action_policies_guild_id", "automod_action_policies", ["guild_id"])

def downgrade() -> None:
    op.drop_index("ix_automod_action_policies_guild_id", table_name="automod_action_policies")
    op.drop_table("automod_action_policies")
