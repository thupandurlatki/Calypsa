from calypsa.models import Base, ChannelLockState, GuildSettings

def test_guild_settings_table_is_registered() -> None:
    assert "guild_settings" in Base.metadata.tables
    assert GuildSettings.__tablename__ == "guild_settings"



def test_channel_lock_state_table_is_registered() -> None:
    assert "channel_lock_states" in Base.metadata.tables
    assert ChannelLockState.__tablename__ == "channel_lock_states"
