"""Add actor-bound authorization for Discord structure recovery."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0028_structure_recovery_requests"
down_revision = "0027_guild_structure_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_structure_recovery_requests",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("request_id", sa.String(length=36), nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("snapshot_id", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("snapshot_checksum", sa.String(length=64), nullable=False),
        sa.Column("preview_fingerprint", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["snapshot_id"], ["guild_structure_snapshots.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("request_id", name="uq_structure_recovery_request_id"),
    )
    op.create_index("ix_guild_structure_recovery_requests_guild_id", "guild_structure_recovery_requests", ["guild_id"])
    op.create_index("ix_guild_structure_recovery_requests_snapshot_id", "guild_structure_recovery_requests", ["snapshot_id"])
    op.create_index("ix_guild_structure_recovery_requests_expires_at", "guild_structure_recovery_requests", ["expires_at"])
    op.create_index(
        "ix_structure_recovery_guild_actor_expiry", "guild_structure_recovery_requests",
        ["guild_id", "actor_id", "expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_structure_recovery_guild_actor_expiry", table_name="guild_structure_recovery_requests")
    op.drop_index("ix_guild_structure_recovery_requests_expires_at", table_name="guild_structure_recovery_requests")
    op.drop_index("ix_guild_structure_recovery_requests_snapshot_id", table_name="guild_structure_recovery_requests")
    op.drop_index("ix_guild_structure_recovery_requests_guild_id", table_name="guild_structure_recovery_requests")
    op.drop_table("guild_structure_recovery_requests")
