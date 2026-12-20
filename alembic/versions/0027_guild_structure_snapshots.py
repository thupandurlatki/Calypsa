"""Persist metadata snapshots for deleted Discord structures."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0027_guild_structure_snapshots"
down_revision = "0026_audit_resource_correlation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_structure_snapshots",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("structure_type", sa.String(length=20), nullable=False),
        sa.Column("structure_id", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="available", nullable=False),
        sa.Column("recovered_by", sa.BigInteger(), nullable=True),
        sa.Column("recovered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_guild_structure_snapshots_guild_id", "guild_structure_snapshots", ["guild_id"])
    op.create_index("ix_guild_structure_snapshots_created_at", "guild_structure_snapshots", ["created_at"])
    op.create_index(
        "ix_structure_snapshots_guild_type_created", "guild_structure_snapshots",
        ["guild_id", "structure_type", "created_at"],
    )
    op.create_index(
        "ix_structure_snapshots_guild_structure", "guild_structure_snapshots",
        ["guild_id", "structure_type", "structure_id"],
    )


def downgrade() -> None:
    op.drop_index("ix_structure_snapshots_guild_structure", table_name="guild_structure_snapshots")
    op.drop_index("ix_structure_snapshots_guild_type_created", table_name="guild_structure_snapshots")
    op.drop_index("ix_guild_structure_snapshots_created_at", table_name="guild_structure_snapshots")
    op.drop_index("ix_guild_structure_snapshots_guild_id", table_name="guild_structure_snapshots")
    op.drop_table("guild_structure_snapshots")
