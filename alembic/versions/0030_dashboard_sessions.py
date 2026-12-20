"""Add encrypted server-side dashboard OAuth sessions."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0030_dashboard_sessions"
down_revision = "0029_structure_recovery_started_at"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "dashboard_sessions",
        sa.Column("session_id_hash", sa.String(length=64), primary_key=True),
        sa.Column("discord_user_id", sa.BigInteger(), nullable=False),
        sa.Column("username", sa.String(length=100), nullable=False),
        sa.Column("access_token_ciphertext", sa.Text(), nullable=False),
        sa.Column("refresh_token_ciphertext", sa.Text(), nullable=False),
        sa.Column("access_token_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index("ix_dashboard_sessions_discord_user_id", "dashboard_sessions", ["discord_user_id"])
    op.create_index("ix_dashboard_sessions_user_expiry", "dashboard_sessions", ["discord_user_id", "expires_at"])
    op.create_index("ix_dashboard_sessions_expiry", "dashboard_sessions", ["expires_at"])


def downgrade() -> None:
    op.drop_index("ix_dashboard_sessions_expiry", table_name="dashboard_sessions")
    op.drop_index("ix_dashboard_sessions_user_expiry", table_name="dashboard_sessions")
    op.drop_index("ix_dashboard_sessions_discord_user_id", table_name="dashboard_sessions")
    op.drop_table("dashboard_sessions")
