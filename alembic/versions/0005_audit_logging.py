"""Add persistent audit events and per-guild log destinations."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0005_audit_logging"
down_revision = "0004_channel_locks"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_audit_settings",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("log_channel_id", sa.BigInteger(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "audit_log_entries",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("event_type", sa.String(length=50), nullable=False),
        sa.Column("actor_id", sa.BigInteger(), nullable=True),
        sa.Column("target_id", sa.BigInteger(), nullable=True),
        sa.Column("channel_id", sa.BigInteger(), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_audit_log_entries_guild_id", "audit_log_entries", ["guild_id"])
    op.create_index("ix_audit_log_entries_event_type", "audit_log_entries", ["event_type"])
    op.create_index("ix_audit_log_entries_created_at", "audit_log_entries", ["created_at"])
    op.execute(sa.text(
        """
        INSERT INTO role_permissions (role_id, permission)
        SELECT roles.id, 'logs.manage'
        FROM guild_roles AS roles
        WHERE roles.name = 'Admin'
          AND NOT EXISTS (
              SELECT 1 FROM role_permissions AS existing
              WHERE existing.role_id = roles.id AND existing.permission = 'logs.manage'
          )
        """
    ))


def downgrade() -> None:
    op.execute(sa.text(
        """
        DELETE FROM role_permissions
        WHERE permission = 'logs.manage'
          AND role_id IN (SELECT id FROM guild_roles WHERE name = 'Admin')
        """
    ))
    op.drop_index("ix_audit_log_entries_created_at", table_name="audit_log_entries")
    op.drop_index("ix_audit_log_entries_event_type", table_name="audit_log_entries")
    op.drop_index("ix_audit_log_entries_guild_id", table_name="audit_log_entries")
    op.drop_table("audit_log_entries")
    op.drop_table("guild_audit_settings")
