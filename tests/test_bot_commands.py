import pytest\n\nfrom calypsa.bot import (
    ban_command,
    audit_group,
    automod_group,
    lock_command,
    lockdown_command,
    purge_command,
    slowmode_command,
    unlock_command,
    case_command,
    kick_command,
    massban_command,
    modstats_command,
    mute_command,
    panic_command,
    ping,
    role_group,
    softban_command,
    timeout_command,
    warn_command,
)


def test_expected_application_commands_are_defined() -> None:
    commands = {
        command.name
        for command in (
            ping,
            warn_command,
            timeout_command,
            mute_command,
            kick_command,
            ban_command,
            softban_command,
            massban_command,
            case_command,
            modstats_command,
        )
    }
    assert commands == {
        "ping",
        "warn",
        "timeout",
        "mute",
        "kick",
        "ban",
        "softban",
        "massban",
        "case",
        "modstats",
    }



def test_role_management_subcommands_are_registered() -> None:
    assert {
        command.name for command in role_group.commands
    } == {"list", "create", "delete", "assign", "revoke", "permission"}



def test_channel_management_commands_are_defined() -> None:
    assert {
        command.name for command in (
            purge_command, lock_command, unlock_command, slowmode_command, lockdown_command, panic_command
        )
    } == {"purge", "lock", "unlock", "slowmode", "lockdown", "panic"}


def test_audit_commands_are_registered() -> None:
    assert {command.name for command in audit_group.commands} == {
        "status", "channel", "disable", "recent", "failed", "retry", "inspect", "stats", "alerts"
    }



def test_automod_commands_are_registered() -> None:
    assert {command.name for command in automod_group.commands} == {
        "status", "enable", "disable", "configure", "keyword-add",
        "keyword-remove", "domain-add", "domain-remove", "rules", "incidents",
        "action-set", "actions",
    }


@pytest.mark.asyncio
async def test_audit_reliability_alert_worker_survives_reservation_finalize_failure(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock
    from calypsa.audit_logging import AuditLogService
    from calypsa.bot import CalypsaBot

    claim = {"channel_id": 44, "alerts": ["terminal_failures"],
             "stats": {"failure_rate_percent": 12.5},
             "claimed_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc)}
    finish_calls = []

    async def fake_claim(self, guild_id):
        return claim

    async def fake_finish(self, guild_id, *, delivered, expected_claimed_at):
        finish_calls.append((guild_id, delivered, expected_claimed_at))
        raise RuntimeError("temporary database failure")

    monkeypatch.setattr(AuditLogService, "claim_reliability_alert", fake_claim)
    monkeypatch.setattr(AuditLogService, "finish_reliability_alert", fake_finish)

    class Session:
        async def __aenter__(self): return self
        async def __aexit__(self, *args): return False

    class Database:
        def session(self): return Session()

    channel = SimpleNamespace(send=AsyncMock())
    guild = SimpleNamespace(id=123, get_channel=lambda channel_id: channel)
    fake_bot = SimpleNamespace(database=Database(), fetch_channel=AsyncMock())

    await CalypsaBot._process_audit_reliability_alert_guild(fake_bot, guild)

    channel.send.assert_awaited_once()
    assert len(finish_calls) == 1
    assert finish_calls[0][0:2] == (123, True)
