"""Add persistent AutoMod configuration, rules and incident history."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0006_automod"
down_revision = "0005_audit_logging"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "guild_automod_settings",
        sa.Column("guild_id", sa.BigInteger(), primary_key=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("spam_threshold", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("spam_window_seconds", sa.Integer(), nullable=False, server_default="8"),
        sa.Column("mention_limit", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("emoji_limit", sa.Integer(), nullable=False, server_default="10"),
        sa.Column("max_attachments", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("block_links", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("block_invites", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "automod_rules",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("rule_type", sa.String(length=20), nullable=False),
        sa.Column("value", sa.String(length=253), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "rule_type", "value", name="uq_automod_rule_guild_type_value"),
    )
    op.create_index("ix_automod_rules_guild_id", "automod_rules", ["guild_id"])
    op.create_table(
        "automod_incidents",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("channel_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("rule_type", sa.String(length=30), nullable=False),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("details", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_automod_incidents_guild_id", "automod_incidents", ["guild_id"])
    op.create_index("ix_automod_incidents_user_id", "automod_incidents", ["user_id"])
    op.create_index("ix_automod_incidents_created_at", "automod_incidents", ["created_at"])

    op.execute(sa.text(
        """
        INSERT INTO role_permissions (role_id, permission)
        SELECT roles.id, defaults.permission
        FROM guild_roles AS roles
        JOIN (
            SELECT 'Admin' AS role_name, 'rbac.manage' AS permission
            UNION ALL SELECT 'Admin', 'automod.manage'
            UNION ALL SELECT 'Moderator', 'logs.view'
            UNION ALL SELECT 'Moderator', 'moderation.case.view'
            UNION ALL SELECT 'Moderator', 'automod.bypass'
        ) AS defaults ON defaults.role_name = roles.name
        WHERE NOT EXISTS (
            SELECT 1 FROM role_permissions AS existing
            WHERE existing.role_id = roles.id AND existing.permission = defaults.permission
        )
        """
    ))


def downgrade() -> None:
    op.execute(sa.text(
        """
        DELETE FROM role_permissions
        WHERE permission IN ('rbac.manage', 'automod.manage', 'logs.view',
                             'moderation.case.view', 'automod.bypass')
          AND role_id IN (SELECT id FROM guild_roles
                          WHERE name IN ('Admin', 'Moderator'))
        """
    ))
    op.drop_index("ix_automod_incidents_created_at", table_name="automod_incidents")
    op.drop_index("ix_automod_incidents_user_id", table_name="automod_incidents")
    op.drop_index("ix_automod_incidents_guild_id", table_name="automod_incidents")
    op.drop_table("automod_incidents")
    op.drop_index("ix_automod_rules_guild_id", table_name="automod_rules")
    op.drop_table("automod_rules")
    op.drop_table("guild_automod_settings")
