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



def test_audit_notification_outbox_table_is_registered() -> None:
    from calypsa.models import AuditNotificationOutbox

    table = Base.metadata.tables["audit_notification_outbox"]
    assert AuditNotificationOutbox.__tablename__ == "audit_notification_outbox"
    assert {"audit_log_entry_id", "guild_id", "channel_id", "payload", "status", "attempts", "available_at", "claimed_at", "delivered_at", "last_failure_category", "created_at"}.issubset(table.columns.keys())
    assert any(index.name == "ix_audit_outbox_status_available" for index in table.indexes)
    assert any(index.name == "ix_audit_outbox_guild_created" for index in table.indexes)
    foreign_keys = list(table.c.audit_log_entry_id.foreign_keys)
    assert len(foreign_keys) == 1
    assert foreign_keys[0].target_fullname == "audit_log_entries.id"
    assert foreign_keys[0].ondelete == "CASCADE"


def test_giveaway_announcement_state_is_persisted_and_indexed() -> None:
    from calypsa.models import CommunityGiveaway

    table = Base.metadata.tables["community_giveaways"]
    assert CommunityGiveaway.__tablename__ == "community_giveaways"
    assert "announcement_sent_at" in table.columns
    assert any(index.name == "ix_community_giveaways_announcement_due" for index in table.indexes)


def test_open_ticket_partial_unique_index_is_registered() -> None:
    from calypsa.models import CommunityTicket

    table = Base.metadata.tables["community_tickets"]
    index = next(
        index for index in table.indexes
        if index.name == "uq_community_tickets_open_guild_opener"
    )
    assert CommunityTicket.__tablename__ == "community_tickets"
    assert index.unique is True
    assert {column.name for column in index.columns} == {"guild_id", "opener_id"}


def test_community_greeting_columns_are_registered():
    from calypsa.models import GuildCommunitySettings

    table = Base.metadata.tables["guild_community_settings"]
    assert GuildCommunitySettings.__tablename__ == "guild_community_settings"
    for column in (
        "welcome_channel_id", "welcome_message", "welcome_dm_message",
        "welcome_include_bots", "leave_channel_id", "leave_message",
        "boost_channel_id", "boost_message",
    ):
        assert column in table.c



def test_invite_tracking_tables_have_guild_scoped_uniqueness_and_indexes():
    from calypsa.models import GuildInviteSnapshot, GuildMemberInviteAttribution

    snapshot = Base.metadata.tables["guild_invite_snapshots"]
    attribution = Base.metadata.tables["guild_member_invite_attributions"]
    assert GuildInviteSnapshot.__tablename__ == "guild_invite_snapshots"
    assert GuildMemberInviteAttribution.__tablename__ == "guild_member_invite_attributions"
    assert any(
        constraint.name == "uq_guild_invite_snapshots_guild_code"
        for constraint in snapshot.constraints
    )
    assert any(
        constraint.name == "uq_guild_member_invite_attribution"
        for constraint in attribution.constraints
    )
    assert any(
        index.name == "ix_guild_member_invite_attributions_recent"
        for index in attribution.indexes
    )
