"""Persist automatic audit reliability alert state."""
from __future__ import annotations
from alembic import op
import sqlalchemy as sa
revision = "0023_audit_reliability_alerts"
down_revision = "0022_audit_notification_attempts"
branch_labels = None
depends_on = None

def upgrade() -> None:
    op.add_column("guild_audit_settings", sa.Column("reliability_alerts_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("guild_audit_settings", sa.Column("reliability_alert_cooldown_seconds", sa.Integer(), nullable=False, server_default="900"))
    op.add_column("guild_audit_settings", sa.Column("reliability_alert_fingerprint", sa.String(length=200), nullable=True))
    op.add_column("guild_audit_settings", sa.Column("reliability_alert_status", sa.String(length=16), nullable=False, server_default="idle"))
    op.add_column("guild_audit_settings", sa.Column("reliability_alert_claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("guild_audit_settings", sa.Column("reliability_alert_sent_at", sa.DateTime(timezone=True), nullable=True))

def downgrade() -> None:
    for column in ("reliability_alert_sent_at", "reliability_alert_claimed_at", "reliability_alert_status", "reliability_alert_fingerprint", "reliability_alert_cooldown_seconds", "reliability_alerts_enabled"):
        op.drop_column("guild_audit_settings", column)
