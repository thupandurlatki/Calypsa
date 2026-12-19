"""Add actor-bound, expiring backup restore authorization records."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0016_backup_restore_requests"
down_revision = "0015_guild_backups"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "guild_backup_restore_requests",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("request_id", sa.String(length=36), nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("backup_id", sa.String(length=36), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("backup_checksum", sa.String(length=64), nullable=False),
        sa.Column("preview_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("request_id", name="uq_backup_restore_request_id"),
    )
    op.create_index("ix_guild_backup_restore_requests_guild_id", "guild_backup_restore_requests", ["guild_id"])
    op.create_index("ix_guild_backup_restore_requests_expires_at", "guild_backup_restore_requests", ["expires_at"])

def downgrade() -> None:
    op.drop_index("ix_guild_backup_restore_requests_expires_at", table_name="guild_backup_restore_requests")
    op.drop_index("ix_guild_backup_restore_requests_guild_id", table_name="guild_backup_restore_requests")
    op.drop_table("guild_backup_restore_requests")
