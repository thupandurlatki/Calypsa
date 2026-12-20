from calypsa.bot import (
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
