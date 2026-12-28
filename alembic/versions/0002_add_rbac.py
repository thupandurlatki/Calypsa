"""Add guild-scoped RBAC roles, assignments, overrides and exemptions."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa

revision = "0002_rbac"
down_revision = "0001_guild_settings"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.create_table(
        "guild_roles",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False, index=True),
        sa.Column("name", sa.String(50), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_system", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "name", name="uq_guild_roles_guild_name"),
    )
    op.create_table(
        "role_permissions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("role_id", sa.Integer(), sa.ForeignKey("guild_roles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("permission", sa.String(100), nullable=False),
        sa.UniqueConstraint("role_id", "permission", name="uq_role_permissions_role_permission"),
    )
    op.create_index("ix_role_permissions_role_id", "role_permissions", ["role_id"])
    op.create_table(
        "member_role_assignments",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.BigInteger(), nullable=False),
        sa.Column("role_id", sa.Integer(), sa.ForeignKey("guild_roles.id", ondelete="CASCADE"), nullable=False),
        sa.Column("granted_by", sa.BigInteger(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "user_id", "role_id", name="uq_member_role_assignment"),
    )
    op.create_index("ix_member_role_assignments_guild_id", "member_role_assignments", ["guild_id"])
    op.create_index("ix_member_role_assignments_user_id", "member_role_assignments", ["user_id"])
    op.create_table(
        "permission_overrides",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("subject_type", sa.String(10), nullable=False),
        sa.Column("subject_id", sa.BigInteger(), nullable=False),
        sa.Column("permission", sa.String(100), nullable=False),
        sa.Column("allowed", sa.Boolean(), nullable=False),
        sa.Column("updated_by", sa.BigInteger(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "subject_type", "subject_id", "permission", name="uq_permission_override_subject"),
    )
    op.create_index("ix_permission_overrides_guild_id", "permission_overrides", ["guild_id"])
    op.create_table(
        "permission_exemptions",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("subject_type", sa.String(10), nullable=False),
        sa.Column("subject_id", sa.BigInteger(), nullable=False),
        sa.Column("scope", sa.String(100), nullable=False, server_default="moderation"),
        sa.Column("reason", sa.String(500), nullable=True),
        sa.Column("created_by", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("guild_id", "subject_type", "subject_id", "scope", name="uq_permission_exemption_subject"),
    )
    op.create_index("ix_permission_exemptions_guild_id", "permission_exemptions", ["guild_id"])

def downgrade() -> None:
    op.drop_table("permission_exemptions")
    op.drop_index("ix_permission_overrides_guild_id", table_name="permission_overrides")
    op.drop_table("permission_overrides")
    op.drop_index("ix_member_role_assignments_user_id", table_name="member_role_assignments")
    op.drop_index("ix_member_role_assignments_guild_id", table_name="member_role_assignments")
    op.drop_table("member_role_assignments")
    op.drop_index("ix_role_permissions_role_id", table_name="role_permissions")
    op.drop_table("role_permissions")
    op.drop_index("ix_guild_roles_guild_id", table_name="guild_roles")
    op.drop_table("guild_roles")
