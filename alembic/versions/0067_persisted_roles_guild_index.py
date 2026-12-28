"""Add the persisted-role guild lookup index without rewriting migration 0066."""
from alembic import op

revision = "0067_persisted_roles_guild_index"
down_revision = "0066_persisted_roles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_persisted_discord_roles_guild_id",
        "persisted_discord_roles",
        ["guild_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_persisted_discord_roles_guild_id",
        table_name="persisted_discord_roles",
    )
