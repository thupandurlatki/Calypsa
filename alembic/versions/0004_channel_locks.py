"""Persist original channel permission overwrites for reversible locks."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0004_channel_locks"
down_revision = "0003_moderation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "channel_lock_states",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("original_overwrite", sa.JSON(), nullable=False),
        sa.Column("locked_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "channel_id", name="uq_channel_lock_state_guild_channel"),
    )
    op.create_index("ix_channel_lock_states_guild_id", "channel_lock_states", ["guild_id"])
    op.execute(sa.text(
        """
        INSERT INTO role_permissions (role_id, permission)
        SELECT roles.id, permissions.permission
        FROM guild_roles AS roles
        CROSS JOIN (
            SELECT 'channels.lock' AS permission
            UNION ALL
            SELECT 'channels.unlock' AS permission
        ) AS permissions
        WHERE roles.name = 'Moderator'
          AND NOT EXISTS (
              SELECT 1 FROM role_permissions AS existing
              WHERE existing.role_id = roles.id
                AND existing.permission = permissions.permission
          )
        """
    ))


def downgrade() -> None:
    op.execute(sa.text(
        """
        DELETE FROM role_permissions
        WHERE permission IN ('channels.lock', 'channels.unlock')
          AND role_id IN (SELECT id FROM guild_roles WHERE name = 'Moderator')
        """
    ))
    op.drop_index("ix_channel_lock_states_guild_id", table_name="channel_lock_states")
    op.drop_table("channel_lock_states")
