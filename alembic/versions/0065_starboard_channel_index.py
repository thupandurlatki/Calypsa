"""Add an index for starboard settings output-channel lookups."""
from alembic import op

revision = "0065_starboard_channel_index"
down_revision = "0064_community_social"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index(
        "ix_guild_starboard_settings_channel_id",
        "guild_starboard_settings",
        ["channel_id"],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_guild_starboard_settings_channel_id",
        table_name="guild_starboard_settings",
    )
