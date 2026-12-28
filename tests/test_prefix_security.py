from contextlib import asynccontextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from calypsa.prefix_commands import PrefixCommands
from calypsa.security import QuarantineService
from calypsa.models import (
    GuildQuarantineSettings, QuarantineRecord, GuildSecuritySettings,
    SecurityAllowlist, SecurityIncident,
)
from calypsa.security_monitor import SecurityEventTracker


def test_prefix_commands_are_registered_on_cog() -> None:
    names = {command.name for command in PrefixCommands.__cog_commands__}
    assert {
        "ping", "warn", "timeout", "kick", "ban", "purge",
        "lock", "unlock", "automod", "quarantine",
    } <= names


def test_quarantine_models_are_in_shared_metadata() -> None:
    assert "guild_quarantine_settings" in GuildQuarantineSettings.metadata.tables
    assert "quarantine_records" in QuarantineRecord.metadata.tables


def test_quarantine_service_exposes_join_screening_and_release() -> None:
    assert callable(QuarantineService.quarantine_if_new)
    assert callable(QuarantineService.release)
    assert callable(QuarantineService.configure)



def test_prefix_commands_cover_all_slash_command_groups() -> None:
    commands = {command.name: command for command in PrefixCommands.__cog_commands__}
    expected = {
        "help", "softban", "case", "modstats", "massban", "slowmode",
        "lockdown", "panic", "role", "audit",
    }
    assert expected <= commands.keys()
    assert {item.name for item in commands["role"].commands} >= {
        "list", "create", "delete", "assign", "revoke", "permission",
    }
    assert {item.name for item in commands["audit"].commands} >= {
        "status", "channel", "disable", "recent",
    }
    assert {item.name for item in commands["automod"].commands} >= {
        "status", "enable", "disable", "configure", "keyword-add",
        "keyword-remove", "domain-add", "domain-remove", "rules", "incidents",
    }



def test_security_models_are_registered_in_shared_metadata() -> None:
    assert "guild_security_settings" in GuildSecuritySettings.metadata.tables
    assert "security_allowlist" in SecurityAllowlist.metadata.tables
    assert "security_incidents" in SecurityIncident.metadata.tables


def test_security_prefix_commands_are_registered() -> None:
    commands = {command.name: command for command in PrefixCommands.__cog_commands__}
    assert "security" in commands
    security = {command.name: command for command in commands["security"].commands}
    assert {"status", "raid", "nuke", "alert", "honeypot", "allow", "incidents"} <= security.keys()
    allow = {command.name for command in security["allow"].commands}
    assert {"add", "remove"} <= allow


def test_security_event_tracker_detects_sliding_window_bursts() -> None:
    tracker = SecurityEventTracker()
    key = ("raid", 123)
    assert not tracker.hit(key, threshold=3, window=10, now=0)
    assert not tracker.hit(key, threshold=3, window=10, now=2)
    assert tracker.hit(key, threshold=3, window=10, now=4)
    assert not tracker.hit(key, threshold=3, window=10, now=20)


def test_security_event_tracker_applies_alert_cooldown() -> None:
    tracker = SecurityEventTracker()
    key = ("nuke", 1, 2, "channel_delete")
    assert tracker.alert_ready(key, cooldown=60, now=100)
    assert not tracker.alert_ready(key, cooldown=60, now=120)
    assert tracker.alert_ready(key, cooldown=60, now=161)


def test_role_lifecycle_prefix_commands_are_registered():
    commands = {command.name: command for command in PrefixCommands.__cog_commands__}
    assert "roles" in commands
    roles = {command.name: command for command in commands["roles"].commands}
    assert {"autorole", "reaction", "temp"} <= roles.keys()
    reaction = {command.name for command in roles["reaction"].commands}
    assert {"add", "remove"} <= reaction


def test_community_prefix_commands_are_registered():
    names = {command.name for command in PrefixCommands.__cog_commands__}
    assert {"community", "suggest", "report", "poll", "poll-results", "afk"} <= names
    groups = {command.name: command for command in PrefixCommands.__cog_commands__}
    community = {command.name for command in groups["community"].commands}
    assert {"config", "review"} <= community


def test_community_models_are_registered():
    from calypsa.models import (
        CommunityPoll, CommunityReport, CommunitySuggestion,
        GuildCommunitySettings, MemberAFK,
    )
    assert {
        "community_polls", "community_reports", "community_suggestions",
        "guild_community_settings", "member_afk",
    } <= set(GuildCommunitySettings.metadata.tables)
    assert CommunityPoll.__tablename__ == "community_polls"
    assert CommunitySuggestion.__tablename__ == "community_suggestions"
    assert CommunityReport.__tablename__ == "community_reports"
    assert MemberAFK.__tablename__ == "member_afk"


def test_community_service_exposes_core_operations():
    from calypsa.community import CommunityService
    assert callable(CommunityService.create_poll)
    assert callable(CommunityService.create_suggestion)
    assert callable(CommunityService.review_suggestion)
    assert callable(CommunityService.create_report)
    assert callable(CommunityService.set_afk)
    assert callable(CommunityService.clear_afk)


def test_giveaway_and_ticket_prefix_commands_are_registered():
    names = {command.name: command for command in PrefixCommands.__cog_commands__}
    assert {"giveaway", "ticket"} <= names.keys()
    giveaway = {command.name for command in names["giveaway"].commands}
    ticket = {command.name for command in names["ticket"].commands}
    assert {"start", "reroll"} <= giveaway
    assert {"setup", "open", "close"} <= ticket


def test_giveaway_and_ticket_models_are_registered():
    from calypsa.models import CommunityGiveaway, CommunityTicket, GuildTicketSettings
    tables = set(CommunityGiveaway.metadata.tables)
    assert {"community_giveaways", "community_tickets", "guild_ticket_settings"} <= tables
    assert CommunityGiveaway.__tablename__ == "community_giveaways"
    assert CommunityTicket.__tablename__ == "community_tickets"
    assert GuildTicketSettings.__tablename__ == "guild_ticket_settings"


def test_community_workflow_service_exposes_giveaway_and_ticket_operations():
    from calypsa.community_workflows import CommunityWorkflowService
    assert callable(CommunityWorkflowService.create_giveaway)
    assert callable(CommunityWorkflowService.join_giveaway)
    assert callable(CommunityWorkflowService.leave_giveaway)
    assert callable(CommunityWorkflowService.draw)
    assert callable(CommunityWorkflowService.configure_tickets)
    assert callable(CommunityWorkflowService.create_ticket)
    assert callable(CommunityWorkflowService.close_ticket)


def test_blacklist_prefix_commands_are_registered():
    groups = {command.name: command for command in PrefixCommands.__cog_commands__}
    assert "blacklist" in groups
    assert {"add", "remove", "list"} <= {command.name for command in groups["blacklist"].commands}


def test_blacklist_model_and_service_are_registered():
    from calypsa.models import ModerationBlacklist
    from calypsa.moderation_blacklist import ModerationBlacklistService
    assert ModerationBlacklist.__tablename__ == "moderation_blacklist"
    assert callable(ModerationBlacklistService.add)
    assert callable(ModerationBlacklistService.remove)
    assert callable(ModerationBlacklistService.get)
    assert callable(ModerationBlacklistService.list)


@pytest.mark.asyncio
async def test_quarantine_release_rejects_actor_below_quarantine_role(monkeypatch):
    import calypsa.security as security_module

    class FakeRole:
        def __init__(self, role_id: int, position: int):
            self.id = role_id
            self.position = position

        def __ge__(self, other):
            return self.position >= other.position

    quarantine_role = FakeRole(700, 10)
    actor = SimpleNamespace(id=200, top_role=FakeRole(701, 5))
    target = SimpleNamespace(id=300, roles=[quarantine_role], remove_roles=AsyncMock())
    guild = SimpleNamespace(
        id=100, owner_id=100, me=SimpleNamespace(top_role=FakeRole(702, 100)),
        get_role=lambda role_id: quarantine_role if role_id == 700 else None,
    )
    actor.guild = guild
    target.guild = guild
    record = SimpleNamespace(
        role_id=700, status="active", released_by=None, released_at=None,
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=record),
        add=Mock(),
        commit=AsyncMock(),
    )

    class AllowedRBAC:
        def __init__(self, _session):
            pass

        async def check(self, _subject, _permission):
            return SimpleNamespace(allowed=True)

    monkeypatch.setattr(security_module, "RBACService", AllowedRBAC)

    with pytest.raises(
        security_module.QuarantineError,
        match="at or above your highest role",
    ):
        await security_module.QuarantineService(session).release(guild, actor, target)

    target.remove_roles.assert_not_awaited()
    session.commit.assert_not_awaited()
    assert record.status == "active"
    assert record.released_by is None


@pytest.mark.asyncio
async def test_security_alert_bounds_untrusted_details_to_discord_embed_limits(monkeypatch):
    import discord
    import calypsa.security_monitor as security_module

    class FakeTextChannel:
        def __init__(self):
            self.kwargs = None

        async def send(self, **kwargs):
            self.kwargs = kwargs

    channel = FakeTextChannel()
    monkeypatch.setattr(security_module.discord, "TextChannel", FakeTextChannel)
    guild = SimpleNamespace(get_channel=lambda _channel_id: channel)
    incident = SimpleNamespace(
        event_type="anti_nuke_threshold",
        created_at=None,
        actor_id=1,
        target_id=2,
        channel_id=3,
        details={
            ("detail_" + str(index)) * 30: ("x" * 2000)
            for index in range(40)
        },
    )

    await security_module.send_security_alert(guild, 99, incident)

    assert channel.kwargs is not None
    embed = channel.kwargs["embed"]
    assert len(embed.fields) <= 25
    assert len(embed) <= 6000
    assert channel.kwargs["allowed_mentions"].to_dict() == discord.AllowedMentions.none().to_dict()


def test_security_alert_cooldown_entries_expire_and_are_pruned():
    tracker = SecurityEventTracker()
    key = ("nuke", 1, 10, "role_delete")
    assert tracker.alert_ready(key, cooldown=60, now=0)
    assert not tracker.alert_ready(key, cooldown=60, now=30)
    assert tracker.alert_ready(key, cooldown=60, now=60)

    stale_key = ("nuke", 1, 11, "role_delete")
    assert tracker.alert_ready(stale_key, cooldown=60, now=0)
    for index in range(253):
        tracker.alert_ready(("nuke", 2, index, "channel_delete"), cooldown=1, now=100)

    # The 256th successful check reclaims entries whose own expiry has passed.
    assert stale_key not in tracker._alert_expiry
    assert key in tracker._alert_expiry
    assert len(tracker._alert_expiry) < 257


def test_security_alert_cooldown_preserves_long_custom_expiry():
    tracker = SecurityEventTracker()
    key = ("nuke", 1, 20, "channel_delete")
    assert tracker.alert_ready(key, cooldown=3600, now=0)
    for index in range(255):
        tracker.alert_ready(("other", index), cooldown=1, now=1000)
    assert not tracker.alert_ready(key, cooldown=3600, now=1001)
    assert tracker.alert_ready(key, cooldown=3600, now=3600)


def test_security_alert_cooldown_rejects_negative_values():
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError, match="Alert cooldown"):
        tracker.alert_ready(("nuke", 1), cooldown=-1, now=0)


def test_security_event_tracker_bounds_keys_and_preserves_evicted_cooldowns() -> None:
    tracker = SecurityEventTracker(max_keys=2)
    first = ("nuke", 1, 10, "role_delete")
    second = ("nuke", 1, 11, "role_delete")
    third = ("nuke", 1, 12, "role_delete")

    assert not tracker.hit(first, threshold=2, window=60, now=1)
    assert tracker.alert_ready(first, cooldown=60, now=1)
    assert not tracker.hit(second, threshold=2, window=60, now=2)
    assert not tracker.hit(third, threshold=2, window=60, now=3)

    assert len(tracker._events) == 2
    assert first not in tracker._events
    assert first in tracker._alert_expiry
    assert not tracker.alert_ready(first, cooldown=60, now=3)
    assert list(tracker._events) == [second, third]


@pytest.mark.parametrize("capacity", [0, -1, True, 1.5])
def test_security_event_tracker_rejects_invalid_capacity(capacity: object) -> None:
    with pytest.raises(ValueError, match="capacity must be a positive integer"):
        SecurityEventTracker(max_keys=capacity)  # type: ignore[arg-type]


def test_security_alert_cooldown_refresh_never_evicts_active_entries_at_capacity() -> None:
    tracker = SecurityEventTracker(max_keys=2)
    refreshed = ("nuke", 1, 10, "role_delete")
    older = ("nuke", 1, 11, "role_delete")
    newcomer = ("nuke", 1, 12, "role_delete")

    assert tracker.alert_ready(refreshed, cooldown=1, now=0)
    assert tracker.alert_ready(older, cooldown=60, now=0)
    assert tracker.alert_ready(refreshed, cooldown=1, now=2)
    assert list(tracker._alert_expiry) == [older, refreshed]

    # Capacity pressure cannot evict the older still-active cooldown, even
    # after the refreshed key moves to the newest LRU position.
    assert tracker.alert_ready(newcomer, cooldown=60, now=3) is False
    assert list(tracker._alert_expiry) == [older, refreshed]
    assert tracker.alert_ready(older, cooldown=60, now=3) is False

    # Expired entries are reclaimed before admitting the new key.
    assert tracker.alert_ready(newcomer, cooldown=60, now=60) is True
    assert older not in tracker._alert_expiry
    assert refreshed not in tracker._alert_expiry
    assert newcomer in tracker._alert_expiry


@pytest.mark.asyncio
async def test_security_configuration_mutations_record_actor_audit_atomically():
    from unittest.mock import AsyncMock, Mock

    from calypsa.models import AuditLogEntry
    from calypsa.security_monitor import SecurityService

    session = Mock()
    session.get = AsyncMock(return_value=None)
    session.scalar = AsyncMock(return_value=None)
    session.flush = AsyncMock()
    session.add = Mock()
    session.commit = AsyncMock()

    service = SecurityService(session)
    await service.configure_raid(10, 20, enabled=True, threshold=8, window=15)
    await service.configure_anti_nuke(10, 21, enabled=True, threshold=4, window=20)
    await service.set_alert_channel(10, 22, 30)
    await service.set_honeypot_channel(10, 23, 31)
    await service.add_allowlist(10, 40, 24, "trusted")

    events = [call.args[0] for call in session.add.call_args_list
              if isinstance(call.args[0], AuditLogEntry)]
    assert [item.event_type for item in events] == [
        "security_raid_config_updated", "security_anti_nuke_config_updated",
        "security_alert_channel_updated", "security_honeypot_channel_updated",
        "security_allowlist_member_added",
    ]
    assert [item.actor_id for item in events] == [20, 21, 22, 23, 24]
    assert events[0].details == {"enabled": True, "threshold": 8, "window_seconds": 15}
    assert events[-1].target_id == 40
    assert session.commit.await_count == 5


@pytest.mark.asyncio
async def test_security_allowlist_removal_audits_only_actual_removals():
    from unittest.mock import AsyncMock, Mock

    from calypsa.models import AuditLogEntry
    from calypsa.security_monitor import SecurityService

    session = Mock()
    session.execute = AsyncMock(return_value=SimpleNamespace(rowcount=1))
    session.add = Mock()
    session.commit = AsyncMock()

    assert await SecurityService(session).remove_allowlist(10, 40, 25) is True
    event = next(call.args[0] for call in session.add.call_args_list
                 if isinstance(call.args[0], AuditLogEntry))
    assert event.event_type == "security_allowlist_member_removed"
    assert event.actor_id == 25
    assert event.target_id == 40

    session.reset_mock()
    session.execute = AsyncMock(return_value=SimpleNamespace(rowcount=0))
    session.commit = AsyncMock()
    assert await SecurityService(session).remove_allowlist(10, 40, 25) is False
    assert not any(isinstance(call.args[0], AuditLogEntry)
                   for call in session.add.call_args_list)
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs",
    [
        {"enabled": "yes"}, {"enabled": 1}, {"threshold": True},
        {"threshold": 1.5}, {"threshold": 101}, {"window": False},
        {"window": 121},
    ],
)
async def test_security_raid_configuration_rejects_invalid_types_and_ranges_before_database(kwargs):
    from calypsa.security_monitor import SecurityError, SecurityService

    session = Mock()
    session.get = AsyncMock()
    with pytest.raises(SecurityError):
        await SecurityService(session).configure_raid(10, 20, **kwargs)
    session.get.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs",
    [
        {"enabled": "false"}, {"enabled": 0}, {"threshold": True},
        {"threshold": 1.5}, {"threshold": 21}, {"window": False},
        {"window": 121},
    ],
)
async def test_security_anti_nuke_configuration_rejects_invalid_types_and_ranges_before_database(kwargs):
    from calypsa.security_monitor import SecurityError, SecurityService

    session = Mock()
    session.get = AsyncMock()
    with pytest.raises(SecurityError):
        await SecurityService(session).configure_anti_nuke(10, 20, **kwargs)
    session.get.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("channel_id", [0, -1, True, 1.5, "30"])
async def test_security_channel_configuration_rejects_invalid_ids_before_database(channel_id):
    from calypsa.security_monitor import SecurityError, SecurityService

    session = Mock()
    session.get = AsyncMock()
    with pytest.raises(SecurityError, match="Channel ID"):
        await SecurityService(session).set_alert_channel(10, 20, channel_id)
    session.get.assert_not_awaited()


@pytest.mark.asyncio
async def test_security_configuration_rejects_invalid_actor_and_allowlist_reason_before_database():
    from calypsa.security_monitor import SecurityError, SecurityService

    session = Mock()
    session.scalar = AsyncMock()
    session.get = AsyncMock()
    with pytest.raises(SecurityError, match="Actor ID"):
        await SecurityService(session).configure_raid(10, True, enabled=True)
    with pytest.raises(SecurityError, match="Member ID"):
        await SecurityService(session).add_allowlist(10, True, 20)
    with pytest.raises(SecurityError, match="Member ID"):
        await SecurityService(session).remove_allowlist(10, 0, 20)
    with pytest.raises(SecurityError, match="reason"):
        await SecurityService(session).add_allowlist(10, 40, 20, reason=123)
    session.get.assert_not_awaited()
    session.scalar.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("guild_id", [0, -1, True, 1.5, "10"])
async def test_security_settings_reject_invalid_guild_ids_before_database(guild_id):
    from calypsa.security_monitor import SecurityError, SecurityService

    session = Mock()
    session.get = AsyncMock()
    with pytest.raises(SecurityError, match="Guild ID"):
        await SecurityService(session).get_settings(guild_id)
    session.get.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "guild_id,user_id",
    [(0, 20), (10, 0), (True, 20), (10, False), (10, 1.5)],
)
async def test_security_allowlist_lookup_rejects_invalid_ids_before_database(guild_id, user_id):
    from calypsa.security_monitor import SecurityError, SecurityService

    session = Mock()
    session.scalar = AsyncMock()
    with pytest.raises(SecurityError):
        await SecurityService(session).is_allowlisted(guild_id, user_id)
    session.scalar.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "kwargs",
    [
        {"guild_id": 0}, {"event_type": 123}, {"event_type": ""},
        {"actor_id": True}, {"target_id": -1}, {"channel_id": 1.5},
        {"details": "not-a-dict"},
    ],
)
async def test_security_incident_rejects_invalid_inputs_before_database(kwargs):
    from calypsa.security_monitor import SecurityError, SecurityService

    session = Mock()
    session.get = AsyncMock()
    session.add = Mock()
    with pytest.raises(SecurityError):
        await SecurityService(session).record_incident(
            kwargs.pop("guild_id", 10), kwargs.pop("event_type", "member_join"),
            **kwargs,
        )
    session.get.assert_not_awaited()
    session.add.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, -1, 26, True, 1.5, "10"])
async def test_security_recent_incidents_reject_invalid_limits_before_database(limit):
    from calypsa.security_monitor import SecurityError, SecurityService

    session = Mock()
    session.scalars = AsyncMock()
    with pytest.raises(SecurityError, match="Incident limit"):
        await SecurityService(session).recent_incidents(10, limit)
    session.scalars.assert_not_awaited()


@pytest.mark.parametrize("threshold", [0, -1, True, 1.5, "2"])
def test_security_event_tracker_rejects_invalid_threshold_without_mutation(threshold):
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError, match="threshold"):
        tracker.hit(("raid", 1), threshold=threshold, window=10, now=0)
    assert not tracker._events


@pytest.mark.parametrize("window", [0, -1, True, 1.5, "10"])
def test_security_event_tracker_rejects_invalid_window_without_mutation(window):
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError, match="window"):
        tracker.hit(("raid", 1), threshold=2, window=window, now=0)
    assert not tracker._events


@pytest.mark.parametrize("now", [True, float("nan"), float("inf"), float("-inf"), "1"])
def test_security_event_tracker_rejects_invalid_hit_clock_without_mutation(now):
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError, match="time"):
        tracker.hit(("raid", 1), threshold=2, window=10, now=now)
    assert not tracker._events


@pytest.mark.parametrize("key", [[], (), ["raid", 1], ("raid", [])])
def test_security_event_tracker_rejects_invalid_hit_keys_without_mutation(key):
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError, match="key"):
        tracker.hit(key, threshold=2, window=10, now=0)
    assert not tracker._events


@pytest.mark.parametrize("cooldown", [-1, True, 1.5, "60"])
def test_security_event_tracker_rejects_invalid_cooldown_without_mutation(cooldown):
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError, match="cooldown"):
        tracker.alert_ready(("raid", 1), cooldown=cooldown, now=0)
    assert not tracker._alert_expiry


@pytest.mark.parametrize("now", [True, float("nan"), float("inf"), float("-inf"), "1"])
def test_security_event_tracker_rejects_invalid_alert_clock_without_mutation(now):
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError, match="time"):
        tracker.alert_ready(("raid", 1), cooldown=60, now=now)
    assert not tracker._alert_expiry


@pytest.mark.parametrize("key", [[], (), ["raid", 1], ("raid", [])])
def test_security_event_tracker_rejects_invalid_alert_keys_without_mutation(key):
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError, match="key"):
        tracker.alert_ready(key, cooldown=60, now=0)
    assert not tracker._alert_expiry


def test_security_event_tracker_accepts_valid_integer_clock_and_zero_cooldown():
    tracker = SecurityEventTracker()
    assert not tracker.hit(("raid", 1), threshold=2, window=10, now=0)
    assert tracker.hit(("raid", 1), threshold=2, window=10, now=1)
    assert tracker.alert_ready(("raid", 1), cooldown=0, now=1)
    assert tracker.alert_ready(("raid", 1), cooldown=0, now=1)


@pytest.mark.parametrize("threshold", [101, 1000])
def test_security_event_tracker_rejects_thresholds_above_supported_maximum(threshold):
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError, match="between 1 and 100"):
        tracker.hit(("raid", 1), threshold=threshold, window=10, now=0)
    assert not tracker._events


@pytest.mark.parametrize("window", [121, 1000])
def test_security_event_tracker_rejects_windows_above_supported_maximum(window):
    tracker = SecurityEventTracker()
    with pytest.raises(ValueError, match="between 1 and 120"):
        tracker.hit(("raid", 1), threshold=2, window=window, now=0)
    assert not tracker._events


def test_security_event_tracker_bounds_event_history_per_key():
    tracker = SecurityEventTracker()
    key = ("raid", 123)
    for index in range(250):
        tracker.hit(key, threshold=100, window=120, now=index / 10)
    assert len(tracker._events[key]) == 100
    assert tracker.hit(key, threshold=100, window=120, now=25)
    assert len(tracker._events[key]) == 100


def test_honeypot_incident_cooldown_is_scoped_to_guild_and_channel():
    tracker = SecurityEventTracker()
    first_channel = ("honeypot", 100, 200)
    second_channel = ("honeypot", 100, 201)
    other_guild = ("honeypot", 101, 200)

    assert tracker.alert_ready(first_channel, cooldown=60, now=0)
    # Different members share one channel-level write/alert budget.
    assert not tracker.alert_ready(first_channel, cooldown=60, now=1)
    assert tracker.alert_ready(second_channel, cooldown=60, now=1)
    assert tracker.alert_ready(other_guild, cooldown=60, now=1)
    assert tracker.alert_ready(first_channel, cooldown=60, now=60)



@pytest.mark.asyncio
async def test_global_lockdown_slow_requires_server_lockdown_permission(monkeypatch):
    import calypsa.prefix_commands as prefix_module

    observed = []

    class FakeDatabase:
        @asynccontextmanager
        async def session(self):
            yield object()

    class DenyGlobalLockdown:
        def __init__(self, _session):
            pass

        async def check(self, subject, permission):
            observed.append((subject.guild_id, subject.user_id, permission))
            return SimpleNamespace(allowed=False)

    database = FakeDatabase()
    guild = SimpleNamespace(id=710, owner_id=711, text_channels=[])
    actor = SimpleNamespace(id=712)
    ctx = SimpleNamespace(reply=AsyncMock(), send=AsyncMock())

    cog = PrefixCommands(SimpleNamespace(database=database))
    cog._database = lambda _ctx: (database, guild, actor)
    monkeypatch.setattr(prefix_module, "RBACService", DenyGlobalLockdown)

    await cog._lockdown(ctx, "slow", "5")

    assert observed == [(guild.id, actor.id, "channels.lockdown")]
    ctx.reply.assert_awaited_once_with(
        "Missing Calypsa permission: channels.lockdown.",
        mention_author=False,
    )
    ctx.send.assert_not_awaited()


def test_prefix_server_wide_lockdown_uses_its_own_permission_for_bulk_operations():
    import inspect

    source = inspect.getsource(PrefixCommands._lockdown)
    assert "channels.lockdown" in source
    assert 'check(subject, "channels.lock")' not in source
    assert "lockdown_slowmode(" in source
    assert "is_slowmode_channel(channel)" in source
    assert "unlock_all(" in source and "allow_lockdown=True" in source
    assert "restore_lockdown_slowmodes(" in source
