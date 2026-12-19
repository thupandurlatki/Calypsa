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
