from calypsa.models import Base, ChannelLockState, GuildSettings

def test_guild_settings_table_is_registered() -> None:
    assert "guild_settings" in Base.metadata.tables
    assert GuildSettings.__tablename__ == "guild_settings"



def test_channel_lock_state_table_is_registered() -> None:
    assert "channel_lock_states" in Base.metadata.tables
    assert ChannelLockState.__tablename__ == "channel_lock_states"


def test_audit_tables_are_registered() -> None:
    from calypsa.models import AuditLogEntry, GuildAuditSettings

    assert "audit_log_entries" in Base.metadata.tables
    assert "guild_audit_settings" in Base.metadata.tables
    assert AuditLogEntry.__tablename__ == "audit_log_entries"
    assert GuildAuditSettings.__tablename__ == "guild_audit_settings"



def test_automod_tables_are_registered() -> None:
    from calypsa.models import AutoModIncident, AutoModRule, GuildAutoModSettings

    assert "guild_automod_settings" in Base.metadata.tables
    assert "automod_rules" in Base.metadata.tables
    assert "automod_incidents" in Base.metadata.tables
    assert GuildAutoModSettings.__tablename__ == "guild_automod_settings"
    assert AutoModRule.__tablename__ == "automod_rules"
    assert AutoModIncident.__tablename__ == "automod_incidents"
