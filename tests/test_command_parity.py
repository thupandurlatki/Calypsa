import discord

from calypsa.command_parity import (
    blacklist_group,
    community_group,
    giveaway_group,
    quarantine_group,
    roles_group,
    security_group,
    suggest_command,
    report_command,
    poll_command,
    poll_results_command,
    afk_command,
    ticket_group,
    warnings_group,
    schedule_group,
    case_note_command,
    case_notes_command,
)


def _names(group):
    return {command.name for command in group.commands}


def test_slash_parity_registers_all_prefix_only_feature_groups():
    assert _names(quarantine_group) == {"setup", "release", "disable"}
    assert _names(security_group) == {"status", "raid", "nuke", "alert", "honeypot", "incidents", "allow"}
    assert _names(roles_group) == {"autorole", "reaction", "temp"}
    assert _names(community_group) == {"config", "review"}
    assert _names(giveaway_group) == {"start", "reroll"}
    assert _names(ticket_group) == {"setup", "open", "close"}
    assert _names(blacklist_group) == {"add", "remove", "list"}
    assert _names(warnings_group) == {"status", "configure", "disable"}


def test_slash_parity_registers_community_standalone_commands():
    assert {command.name for command in (
        suggest_command, report_command, poll_command, poll_results_command, afk_command
    )} == {"suggest", "report", "poll", "poll-results", "afk"}


def test_nested_slash_groups_have_expected_subcommands():
    security_allow = next(command for command in security_group.commands if command.name == "allow")
    roles_reaction = next(command for command in roles_group.commands if command.name == "reaction")
    community_config = next(command for command in community_group.commands if command.name == "config")
    assert _names(security_allow) == {"add", "remove"}
    assert _names(roles_reaction) == {"add", "remove"}
    assert _names(community_config) == {"suggestions", "reports"}



def test_advanced_moderation_standalone_slash_commands_are_registered():
    assert {case_note_command.name, case_notes_command.name} == {"case-note", "case-notes"}

def test_backup_slash_group_exposes_safe_snapshot_operations():
    from calypsa.command_parity import backup_group
    assert _names(backup_group) == {"create", "list", "verify", "preview", "restore-request", "restore-confirm"}


def test_scheduler_slash_group_exposes_all_operations_including_health():
    assert _names(schedule_group) == {
        "create", "list", "cancel", "health", "inspect", "resolve", "retry",
        "requests", "approve", "reject",
    }


def test_scheduler_prefix_group_exposes_all_operations_including_health():
    from calypsa.prefix_commands import PrefixCommands
    assert {command.name for command in PrefixCommands.schedule_prefix.commands} == {
        "create", "list", "cancel", "health", "inspect", "resolve", "retry",
        "requests", "approve", "reject",
    }


def test_scheduler_group_is_registered_in_slash_command_tree():
    from calypsa.command_parity import register_parity_commands

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    register_parity_commands(tree)

    schedule = next(command for command in tree.get_commands() if command.name == "schedule")
    assert _names(schedule) == {
        "create", "list", "cancel", "health", "inspect", "resolve", "retry",
        "requests", "approve", "reject",
    }
