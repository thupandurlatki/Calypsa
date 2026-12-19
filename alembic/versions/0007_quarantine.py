"""Add account-age quarantine configuration and records."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0007_quarantine"
down_revision = "0006_automod"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "guild_quarantine_settings",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("quarantine_role_id", sa.BigInteger(), nullable=False),
        sa.Column("min_account_age_days", sa.Integer(), nullable=False, server_default="7"),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "quarantine_records",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role_id", sa.BigInteger(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="active"),
        sa.Column("released_by", sa.BigInteger(), nullable=True),
        sa.Column("released_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "user_id", name="uq_quarantine_record_guild_user"),
    )
    op.create_index("ix_quarantine_records_guild_id", "quarantine_records", ["guild_id"])
    op.create_index("ix_quarantine_records_user_id", "quarantine_records", ["user_id"])

def downgrade() -> None:
    op.drop_index("ix_quarantine_records_user_id", table_name="quarantine_records")
    op.drop_index("ix_quarantine_records_guild_id", table_name="quarantine_records")
    op.drop_table("quarantine_records")
    op.drop_table("guild_quarantine_settings")
