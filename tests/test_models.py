from calypsa.models import Base, GuildSettings

def test_guild_settings_table_is_registered() -> None:
    assert "guild_settings" in Base.metadata.tables
    assert GuildSettings.__tablename__ == "guild_settings"
