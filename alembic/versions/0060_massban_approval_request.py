"""Persist second-staff massban approval requests."""
from alembic import op
import sqlalchemy as sa

revision = "0060_massban_approval_request"
down_revision = "0059_audit_actor_target_combo"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "massban_approval_requests",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("guild_id", sa.BigInteger(), nullable=False),
        sa.Column("requester_id", sa.BigInteger(), nullable=False),
        sa.Column("target_user_ids", sa.JSON(), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reviewer_id", sa.BigInteger(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.String(length=500), nullable=True),
        sa.Column("results", sa.JSON(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_massban_approval_requests_guild_id", "massban_approval_requests", ["guild_id"])
    op.create_index("ix_massban_approval_requests_status", "massban_approval_requests", ["status"])
    op.create_index("ix_massban_approval_requests_expires_at", "massban_approval_requests", ["expires_at"])
    op.create_index(
        "ix_massban_approval_guild_status_expiry", "massban_approval_requests",
        ["guild_id", "status", "expires_at"],
    )


def downgrade() -> None:
    op.drop_index("ix_massban_approval_guild_status_expiry", table_name="massban_approval_requests")
    op.drop_index("ix_massban_approval_requests_expires_at", table_name="massban_approval_requests")
    op.drop_index("ix_massban_approval_requests_status", table_name="massban_approval_requests")
    op.drop_index("ix_massban_approval_requests_guild_id", table_name="massban_approval_requests")
    op.drop_table("massban_approval_requests")
