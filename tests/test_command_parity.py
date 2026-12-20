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
    role_group,
    role_permission_choices,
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

def test_role_permission_slash_command_has_permission_autocomplete_and_explicit_toggle_choices():
    command = next(item for item in role_group.commands if item.name == "permission")
    assert command.parameters[0].name == "role_id"
    assert command.parameters[1].name == "permission"
    assert command.parameters[2].name == "enabled"
    assert command.parameters[2].type is discord.AppCommandOptionType.string
    assert [(choice.name, choice.value) for choice in command._params["enabled"].choices] == [
        ("True", "true"),
        ("False", "false"),
    ]
    assert callable(command._params["permission"].autocomplete)


def test_role_permission_autocomplete_filters_known_permissions_and_caps_at_25():
    all_choices = role_permission_choices("")
    assert all(choice.value for choice in all_choices)
    assert len(all_choices) == 25
    assert [choice.value for choice in all_choices] == sorted(choice.value for choice in all_choices)
    filtered = role_permission_choices("moderation.")
    assert filtered
    assert all(choice.value.startswith("moderation.") for choice in filtered)
    assert role_permission_choices("not-a-permission") == []


def test_role_permission_group_is_registered_in_slash_command_tree():
    from calypsa.command_parity import register_parity_commands

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    from calypsa.bot import role_group as core_role_group

    tree.add_command(core_role_group)
    register_parity_commands(tree)
    role = next(command for command in tree.get_commands() if command.name == "role")
    assert "permission" in _names(role)
    assert {"list", "create", "delete", "assign", "revoke", "permission"} <= _names(role)



def test_runtime_status_is_available_through_prefix_and_slash_interfaces():
    from calypsa.bot import status_command
    from calypsa.prefix_commands import PrefixCommands

    assert status_command.name == "status"
    assert PrefixCommands.status_prefix.name == "status"
