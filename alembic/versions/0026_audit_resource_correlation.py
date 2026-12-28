"""Add generic Discord resource correlation to audit events."""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0026_audit_resource_correlation"
down_revision = "0025_audit_history_retention"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("audit_log_entries", sa.Column("resource_type", sa.String(length=32), nullable=True))
    op.add_column("audit_log_entries", sa.Column("resource_id", sa.BigInteger(), nullable=True))
    op.create_index(
        "ix_audit_log_entries_guild_resource_created", "audit_log_entries",
        ["guild_id", "resource_type", "resource_id", "created_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_audit_log_entries_guild_resource_created", table_name="audit_log_entries")
    op.drop_column("audit_log_entries", "resource_id")
    op.drop_column("audit_log_entries", "resource_type")
