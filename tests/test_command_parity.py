import inspect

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
    report_resolve_command,
    poll_command,
    poll_results_command,
    poll_close_command,
    afk_command,
    ticket_group,
    ticket_list,
    ticket_history_list,
    ticket_finalize,
    ticket_stats,
    warnings_group,
    mute_role_group,
    schedule_group,
    case_note_command,
    case_notes_command,
)


def _names(group):
    return {command.name for command in group.commands}


def test_slash_parity_registers_all_prefix_only_feature_groups():
    assert _names(quarantine_group) == {"setup", "release", "disable"}
    assert _names(security_group) == {"status", "raid", "nuke", "alert", "honeypot", "incidents", "allow", "recovery"}
    assert _names(roles_group) == {"autorole", "persist", "reaction", "snapshots", "temp"}
    assert _names(community_group) == {"config", "review"}
    assert _names(giveaway_group) == {"start", "reroll"}
    assert _names(ticket_group) == {"setup", "config", "panel", "panel-disable", "panels", "list", "history", "stats", "finalize", "open", "close"}
    from calypsa.prefix_commands import PrefixCommands
    assert {command.name for command in PrefixCommands.ticket_prefix.commands} == {"setup", "config", "panel", "panel-disable", "panels", "list", "history", "stats", "finalize", "open", "close"}
    assert _names(blacklist_group) == {"add", "remove", "list"}
    assert _names(warnings_group) == {"status", "configure", "disable"}
    assert _names(mute_role_group) == {"setup", "apply", "remove"}


def test_slash_parity_registers_community_standalone_commands():
    assert {command.name for command in (
        suggest_command, report_command, poll_command, poll_results_command, poll_close_command, afk_command
    )} == {"suggest", "report", "poll", "poll-results", "poll-close", "afk"}


def test_nested_slash_groups_have_expected_subcommands():
    security_allow = next(command for command in security_group.commands if command.name == "allow")
    roles_reaction = next(command for command in roles_group.commands if command.name == "reaction")
    roles_persist = next(command for command in roles_group.commands if command.name == "persist")
    roles_snapshots = next(command for command in roles_group.commands if command.name == "snapshots")
    community_config = next(command for command in community_group.commands if command.name == "config")
    assert _names(security_allow) == {"add", "remove"}
    assert _names(roles_reaction) == {"add", "remove"}
    assert _names(roles_persist) == {"add", "remove", "list"}
    assert _names(roles_snapshots) == {"status", "enable", "disable", "clear"}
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

def test_role_permission_slash_command_has_permission_autocomplete_and_boolean_toggle():
    from calypsa.bot import role_group as core_role_group

    command = next(item for item in core_role_group.commands if item.name == "permission")
    assert [parameter.name for parameter in command.parameters] == [
        "role_id", "permission", "enabled",
    ]
    assert command.parameters[2].type is discord.AppCommandOptionType.boolean
    assert callable(command._params["permission"].autocomplete)
    description = str(command._params["permission"].description)
    assert "25 suggestions max" in description
    assert "/permission-catalog" in description


import pytest


@pytest.mark.asyncio
async def test_role_permission_autocomplete_filters_known_permissions_and_caps_at_25():
    from calypsa.bot import role_permission_autocomplete

    all_choices = await role_permission_autocomplete(None, "")
    assert all(choice.value for choice in all_choices)
    assert len(all_choices) == 25
    filtered = await role_permission_autocomplete(None, "moderation.")
    assert filtered
    assert all(choice.value.startswith("moderation.") for choice in filtered)
    massban = await role_permission_autocomplete(None, "moderation.massban")
    assert {choice.value for choice in massban} == {
        "moderation.massban", "moderation.massban.approve",
        "moderation.massban.bypass_approval",
    }
    assert await role_permission_autocomplete(None, "not-a-permission") == []


def test_permissions_inspection_command_is_registered_for_prefix_and_slash():
    from calypsa.bot import permissions_command
    from calypsa.prefix_commands import PrefixCommands

    assert permissions_command.name == "permissions"
    assert hasattr(PrefixCommands, "permissions_prefix")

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

    # Both command surfaces feed the same bounded health telemetry.
    from calypsa.bot import CalypsaBot
    from calypsa.health import command_latency_metrics, record_command_latency

    assert hasattr(CalypsaBot, "on_command")
    assert hasattr(CalypsaBot, "on_command_completion")
    assert hasattr(CalypsaBot, "on_interaction")
    assert hasattr(CalypsaBot, "on_app_command_completion")
    assert hasattr(CalypsaBot, "on_app_command_error")
    assert callable(command_latency_metrics)
    assert callable(record_command_latency)


def test_complete_registered_prefix_inventory_has_slash_counterparts():
    """Guard the full command picker inventory, not only selected feature groups."""
    from types import SimpleNamespace

    from calypsa.bot import register_core_commands
    from calypsa.prefix_commands import PrefixCommands

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    register_core_commands(SimpleNamespace(tree=tree))

    prefix_roots = {
        command.name
        for command in PrefixCommands.__cog_commands__
        if command.parent is None
    }
    slash_roots = {command.name for command in tree.get_commands()}

    # "mute" is a deliberate slash alias for the prefix command's "timeout".
    assert slash_roots == prefix_roots | {"mute", "unlock-all"}
    assert "unlock-all" in slash_roots

    def flatten(commands, parent=""):
        result = set()
        for command in commands:
            qualified = f"{parent} {command.name}".strip()
            result.add(qualified)
            if isinstance(command, discord.app_commands.Group):
                result.update(flatten(command.commands, qualified))
        return result

    # Cog metadata keeps nested commands as separate entries, so use their
    # qualified names instead of relying on group child lists.
    prefix_paths = {
        command.qualified_name for command in PrefixCommands.__cog_commands__
    }
    slash_paths = flatten(tree.get_commands())
    # Prefix timeout exposes mute as an alias, while slash publishes it explicitly.
    assert slash_paths == prefix_paths | {"mute", "unlock-all"}



def test_full_server_unlock_slash_command_is_registered():
    from calypsa.bot import unlock_all_command

    assert unlock_all_command.name == "unlock-all"



def test_lockdown_prefix_exposes_slowmode_mode_and_optional_duration():
    from calypsa.prefix_commands import PrefixCommands

    command = next(item for item in PrefixCommands.__cog_commands__ if item.name == "lockdown")
    assert command.signature == "<mode> [seconds]"



def test_lockdown_prefix_accepts_text_duration_for_disable_alias():
    from calypsa.prefix_commands import PrefixCommands

    command = next(item for item in PrefixCommands.__cog_commands__ if item.name == "lockdown")
    assert command.signature == "<mode> [seconds]"
    assert command.params["seconds"].annotation == (str | None)


def test_lockdown_internal_helper_uses_mode_not_confirmation_parameter():
    from calypsa.prefix_commands import PrefixCommands

    parameters = inspect.signature(PrefixCommands._lockdown).parameters
    assert list(parameters) == ["self", "ctx", "mode", "seconds"]
    assert parameters["seconds"].default is None


def test_lockdown_slowmode_targets_all_supported_message_channels():
    from pathlib import Path

    source = Path("src/calypsa/prefix_commands.py").read_text()
    start = source.index('        if mode == "slow":')
    end = source.index('        if mode in {"disable", "off", "restore"}:', start)
    slowmode_branch = source[start:end]
    assert "guild.channels" in slowmode_branch
    assert "is_slowmode_channel(channel)" in slowmode_branch
    assert "lockdown_slowmode(" in slowmode_branch
    assert "ctx.channel" not in slowmode_branch
    assert 'in {"disable", "off", "0"}' in slowmode_branch


def test_lockdown_slow_disable_and_full_modes_need_no_confirmation_prompt():
    from pathlib import Path

    source = Path("src/calypsa/prefix_commands.py").read_text()
    start = source.index("    async def _lockdown(")
    end = source.index("    # RBAC role commands", start)
    handler = source[start:end]
    assert 'if mode == "slow":' in handler
    assert 'if mode in {"disable", "off", "restore"}:' in handler
    assert 'if mode != "full":' in handler
    assert "To confirm a full-server lockdown" not in handler
    assert "Full-server lockdown successful." in handler
    assert 'if mode != "full":' in handler
    assert "Full-server lockdown successful." in handler


def test_full_lockdown_commands_execute_without_confirmation_ui():
    from pathlib import Path

    prefix = Path("src/calypsa/prefix_commands.py").read_text()
    bot = Path("src/calypsa/bot.py").read_text()
    assert "To confirm a full-server lockdown" not in prefix
    assert "ChannelLockdownConfirmView(client, interaction.guild, actor, channels)" not in bot
    assert "Full-server lockdown successful." in prefix
    assert "Full-server lockdown successful." in bot


def test_full_lockdown_command_descriptions_match_immediate_slash_behavior():
    from calypsa.bot import lockdown_command, panic_command

    assert "immediately" in lockdown_command.description.casefold()
    assert "immediately" in panic_command.description.casefold()
    assert "confirm" not in panic_command.description.casefold()
    assert "await lockdown_command.callback(interaction)" in inspect.getsource(
        panic_command.callback
    )





def test_audit_prefix_and_slash_recovery_commands_have_parity():
    from calypsa.bot import audit_group
    from calypsa.prefix_commands import PrefixCommands

    prefix = {command.qualified_name.split(" ", 1)[1]
              for command in PrefixCommands.__cog_commands__
              if command.qualified_name.startswith("audit ")}
    slash = {command.name for command in audit_group.commands}
    assert prefix == slash
    assert {"failed", "retry"} <= prefix



def test_audit_prefix_and_slash_diagnostics_commands_have_parity():
    from calypsa.bot import audit_group
    from calypsa.prefix_commands import PrefixCommands

    prefix = {command.qualified_name.split(" ", 1)[1]
              for command in PrefixCommands.__cog_commands__
              if command.qualified_name.startswith("audit ")}
    slash = {command.name for command in audit_group.commands}
    assert prefix == slash
    assert {"inspect", "stats", "alerts", "case", "resource", "export", "retention"} <= prefix
    assert {"alerts", "case", "resource", "export", "retention"} <= slash


def test_security_recovery_prefix_and_slash_commands_have_parity():
    from calypsa.command_parity import security_group
    from calypsa.prefix_commands import PrefixCommands

    prefix = {
        command.qualified_name.rsplit(" ", 1)[-1]
        for command in PrefixCommands.__cog_commands__
        if command.qualified_name.startswith("security recovery ")
    }
    recovery = next(command for command in security_group.commands if command.name == "recovery")
    slash = {command.name for command in recovery.commands}
    assert prefix == slash == {"list", "preview", "request", "confirm", "resolve"}


def test_voice_test_is_registered_with_prefix_slash_parity_and_admin_permission():
    from calypsa.bot import voice_test_command
    from calypsa.prefix_commands import PrefixCommands
    from calypsa.rbac import BUILTIN_ROLE_PERMISSIONS, RBAC_PERMISSION_CATALOG

    assert voice_test_command.name == "voice-test"
    assert PrefixCommands.voice_test_prefix.name == "voice-test"
    assert "voice.test" in RBAC_PERMISSION_CATALOG
    assert "*" in BUILTIN_ROLE_PERMISSIONS["Admin"]
    assert voice_test_command.guild_only is True


def test_voice_test_command_is_in_the_registered_slash_tree():
    from calypsa.bot import register_core_commands

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    register_core_commands(type("BotStub", (), {"tree": tree})())
    assert any(command.name == "voice-test" for command in tree.get_commands())


def test_permission_catalog_has_prefix_and_slash_parity():
    from calypsa.bot import permission_catalog_command
    from calypsa.prefix_commands import PrefixCommands

    prefix = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "permission-catalog"
    )
    assert prefix.name == permission_catalog_command.name == "permission-catalog"


def test_permission_catalog_prefix_exposes_page_argument():
    from calypsa.prefix_commands import PrefixCommands

    command = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "permission-catalog"
    )
    assert command.params["page"].default == 1


def test_panic_prefix_is_immediate_and_argument_free():
    from calypsa.prefix_commands import PrefixCommands
    from calypsa.bot import panic_command

    prefix = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "panic"
    )
    assert not prefix.params
    assert panic_command.name == "panic"


def test_legacy_lockdown_confirmation_ui_and_mode_are_removed():
    from pathlib import Path

    bot_source = Path("src/calypsa/bot.py").read_text()
    prefix_source = Path("src/calypsa/prefix_commands.py").read_text()

    assert "class ChannelLockdownConfirmView" not in bot_source
    assert "Confirm lockdown" not in bot_source
    assert "Lockdown cancelled." not in bot_source
    assert 'if mode != "full":' in prefix_source
    assert '{"full", "confirm"}' not in prefix_source


def test_lockdown_slash_command_matches_prefix_modes():
    import discord
    from calypsa.bot import lockdown_command, panic_command
    from calypsa.prefix_commands import PrefixCommands

    slash = next(
        command for command in (
            lockdown_command,
        )
        if command.name == "lockdown"
    )
    prefix = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "lockdown"
    )
    assert slash.name == prefix.name == "lockdown"
    assert [parameter.name for parameter in slash.parameters] == ["mode", "seconds"]
    assert slash._params["mode"].default == "full"
    assert slash._params["mode"].type is discord.AppCommandOptionType.string
    assert {choice.value for choice in slash._params["mode"].choices} == {
        "full", "slow", "disable",
    }
    assert slash._params["seconds"].min_value == 0
    assert slash._params["seconds"].max_value == 21600
    assert slash._params["seconds"].required is False
    assert panic_command.name == "panic"


def test_social_slash_groups_have_prefix_command_parity():
    from calypsa.command_parity import counter_group, custom_commands_group, starboard_group, sticky_group
    assert _names(counter_group) == {"list", "add", "remove"}
    assert _names(custom_commands_group) == {"list", "add", "remove"}
    assert _names(starboard_group) == {"status", "set", "disable"}
    assert _names(sticky_group) == {"list", "set", "remove"}


def test_read_only_info_commands_have_complete_prefix_slash_parity():
    from types import SimpleNamespace

    from calypsa.bot import register_core_commands
    from calypsa.prefix_commands import PrefixCommands

    expected = {"serverinfo", "userinfo", "roleinfo", "channelinfo", "membercount"}
    prefix = {
        command.name for command in PrefixCommands.__cog_commands__
        if command.parent is None
    }
    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    register_core_commands(SimpleNamespace(tree=tree))
    slash = {command.name for command in tree.get_commands()}

    assert expected <= prefix
    assert expected <= slash
    assert {name for name in slash if name in expected} == {
        name for name in prefix if name in expected
    }


def test_persistent_role_commands_have_prefix_slash_parity():
    from calypsa.command_parity import roles_group
    from calypsa.prefix_commands import PrefixCommands

    prefix_persist = {
        command.qualified_name.rsplit(" ", 1)[-1]
        for command in PrefixCommands.__cog_commands__
        if command.qualified_name.startswith("roles persist ")
    }
    prefix_snapshots = {
        command.qualified_name.rsplit(" ", 1)[-1]
        for command in PrefixCommands.__cog_commands__
        if command.qualified_name.startswith("roles snapshots ")
    }
    slash_persist_group = next(command for command in roles_group.commands if command.name == "persist")
    slash_snapshots_group = next(command for command in roles_group.commands if command.name == "snapshots")
    slash_persist = {command.name for command in slash_persist_group.commands}
    slash_snapshots = {command.name for command in slash_snapshots_group.commands}
    assert prefix_persist == slash_persist == {"add", "remove", "list"}
    assert prefix_snapshots == slash_snapshots == {"status", "enable", "disable", "clear"}



def test_quarantine_disable_slash_passes_domain_objects_to_service():
    """Guard the slash adapter against passing raw IDs to the object-based service API."""
    import inspect
    from calypsa.command_parity import quarantine_disable

    source = inspect.getsource(quarantine_disable.callback)
    assert "QuarantineService(session).disable(guild, actor)" in source
    assert "QuarantineService(session).disable(guild.id, actor.id)" not in source



def test_quarantine_disable_slash_translates_domain_errors_like_prefix():
    """The slash command must return actionable service errors, not fail the interaction."""
    import inspect
    from calypsa.command_parity import quarantine_disable

    source = inspect.getsource(quarantine_disable.callback)
    assert "except QuarantineError as exc:" in source
    assert 'f"Action denied: {exc}"' in source
    assert 'ephemeral=True' in source



def test_security_allow_remove_slash_passes_actor_for_audit_attribution():
    """The slash adapter must satisfy the service's actor-attributed removal contract."""
    import inspect
    from calypsa.command_parity import security_allow_remove

    source = inspect.getsource(security_allow_remove.callback)
    assert "_, db, guild, actor = ctx" in source
    assert "remove_allowlist(guild.id, member.id, actor.id)" in source
    assert "remove_allowlist(guild.id, member.id)" not in source



def test_structure_recovery_confirm_slash_quarantines_ambiguous_outcomes():
    """Slash recovery must preserve the prefix command's no-retry safety rule."""
    import inspect
    from calypsa.command_parity import security_recovery_confirm

    source = inspect.getsource(security_recovery_confirm.callback)
    assert "outcome_unknown = recovery_outcome_is_ambiguous(exc)" in source
    assert "outcome_unknown=outcome_unknown" in source
    assert "The snapshot remains locked for recovery; do not request it again." in source
    assert "The snapshot is available for a new authorization request." in source



def test_roles_autorole_disable_slash_preserves_actor_attribution():
    import inspect
    from calypsa.command_parity import roles_autorole

    source = inspect.getsource(roles_autorole.callback)
    assert "clear_autorole(guild.id, actor.id)" in source
    assert "clear_autorole(guild.id)" not in source


def test_roles_reaction_remove_slash_preserves_actor_attribution():
    import inspect
    from calypsa.command_parity import roles_reaction_remove

    source = inspect.getsource(roles_reaction_remove.callback)
    assert "_, db, guild, actor = ctx" in source
    assert "remove_reaction_role(guild.id, mid, emoji, actor.id)" in source
    assert "remove_reaction_role(guild.id, mid, emoji)" not in source



def test_ticket_open_slash_cleans_up_partial_channel_and_audits_outcomes():
    import inspect
    from calypsa.command_parity import ticket_open

    source = inspect.getsource(ticket_open.callback)
    assert "except IntegrityError:" in source
    assert "except Exception:" in source
    assert "await channel.delete(reason=\"Calypsa ticket creation failed before persistence\")" in source
    assert "ticket_channel_cleanup_failed" in source
    assert '"ticket_opened"' in source
    assert "item = await CommunityWorkflowService(session).create_ticket(guild.id, channel.id, actor.id)" in source
    assert "await interaction.response.defer(ephemeral=True)" in source



def test_ticket_close_slash_archives_complete_transcript_before_closing():
    import inspect
    from calypsa.command_parity import ticket_close

    source = inspect.getsource(ticket_close.callback)
    assert "build_ticket_transcript(messages)" in source
    assert "discord.File(" in source
    assert "marker = f\"[Calypsa ticket transcript #{item.id}]\"" in source
    assert "if not isinstance(destination, discord.TextChannel):" in source
    assert "the ticket remains open" in source
    assert source.index("await destination.send(") < source.index("closed = await service.close_ticket(")
    assert '"ticket_closed"' in source
    assert '"ticket_channel_delete_failed"' in source
    assert source.index("await service.close_ticket(") < source.index("await interaction.channel.delete(delay=10)")



def test_temporary_role_prefix_and_slash_reject_untracked_preexisting_roles():
    import inspect
    from calypsa.command_parity import roles_temp
    from calypsa.prefix_commands import PrefixCommands

    slash_source = inspect.getsource(roles_temp.callback)
    prefix_source = inspect.getsource(PrefixCommands.roles_temp_prefix.callback)

    assert "temporary_role_grant_is_safe" in slash_source
    assert "already_has_role=(role in member.roles)" in slash_source
    assert "Member already has this role without a tracked temporary expiry" in slash_source
    assert slash_source.index("temporary_role_grant_is_safe") < slash_source.index(
        "grant_temporary_role("
    )

    assert "temporary_role_grant_is_safe" in prefix_source
    assert "already_has_role=(role in target.roles)" in prefix_source
    assert "Member already has this role without a tracked temporary expiry" in prefix_source
    assert prefix_source.index("temporary_role_grant_is_safe") < prefix_source.index(
        "grant_temporary_role("
    )


def test_report_resolution_is_registered_for_prefix_and_slash_with_staff_permission():
    from calypsa.prefix_commands import PrefixCommands

    prefix = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "report-resolve"
    )
    assert prefix.name == report_resolve_command.name == "report-resolve"
    assert [parameter.name for parameter in report_resolve_command.parameters] == ["report_id"]
    assert report_resolve_command.parameters[0].type is discord.AppCommandOptionType.integer
    source = inspect.getsource(report_resolve_command.callback)
    prefix_source = inspect.getsource(prefix.callback)
    assert '_context(interaction, "community.manage", already_deferred=True)' in source
    assert '_community_allowed(ctx, "community.manage")' in prefix_source
    assert "resolve_report(guild.id, report_id, actor.id)" in source
    assert "community_report_resolved" not in source  # Audit is owned by the shared service.


def test_report_resolution_discloses_best_effort_staff_message_update_failures():
    from calypsa.command_parity import report_resolve_command
    from calypsa.prefix_commands import PrefixCommands

    prefix_source = inspect.getsource(PrefixCommands.report_resolve_prefix.callback)
    slash_source = inspect.getsource(report_resolve_command.callback)
    for source in (prefix_source, slash_source):
        assert "discord.NotFound, discord.Forbidden, discord.HTTPException" in source
        assert "The report state and audit record are saved" in source
        assert "embeds = [discord.Embed.from_dict(existing.to_dict()) for existing in message.embeds]" in source
        assert "message.edit(embeds=embeds" in source
        assert "resolve_report(guild.id, report_id, actor.id)" in source


@pytest.mark.asyncio
async def test_deferred_context_errors_use_followup_instead_of_second_initial_response():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.command_parity import _context

    interaction = SimpleNamespace(
        guild=None,
        user=None,
        client=None,
        response=SimpleNamespace(send_message=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
    )
    assert await _context(interaction, "community.manage", already_deferred=True) is None
    interaction.response.send_message.assert_not_awaited()
    interaction.followup.send.assert_awaited_once_with(
        "This command can only be used in a server.",
        ephemeral=True,
    )


@pytest.mark.asyncio
async def test_context_detects_an_already_acknowledged_interaction_without_explicit_flag():
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.command_parity import _context

    interaction = SimpleNamespace(
        guild=None,
        user=None,
        client=None,
        response=SimpleNamespace(
            is_done=lambda: True,
            send_message=AsyncMock(),
        ),
        followup=SimpleNamespace(send=AsyncMock()),
    )
    assert await _context(interaction) is None
    interaction.response.send_message.assert_not_awaited()
    interaction.followup.send.assert_awaited_once_with(
        "This command can only be used in a server.",
        ephemeral=True,
    )


def test_report_submission_defers_and_distinguishes_persistence_from_message_refresh():
    from calypsa.command_parity import report_command
    from calypsa.prefix_commands import PrefixCommands

    slash_source = inspect.getsource(report_command.callback)
    prefix_source = inspect.getsource(PrefixCommands.report_prefix.callback)
    assert slash_source.index("interaction.response.defer") < slash_source.index("_context(")
    assert slash_source.index("interaction.response.defer") < slash_source.index("db.session(")
    for source in (slash_source, prefix_source):
        assert "Not recorded · Please disregard" in source
        assert "was recorded, but the staff message status could not be updated" in source
        assert "The report could not be recorded" in source


def test_context_documents_deferred_response_contract():
    from calypsa.command_parity import _context

    assert "already_deferred only after response.defer()" in inspect.getdoc(_context)


def test_poll_close_command_uses_staff_permission_and_deferred_followup():
    import inspect
    from calypsa.command_parity import poll_close_command

    source = inspect.getsource(poll_close_command.callback)
    assert "interaction.response.defer(ephemeral=True)" in source
    assert '_context(interaction, "community.poll", already_deferred=True)' in source
    assert "close_poll(guild.id, poll_id, actor.id, counts)" in source
    assert "clear_reactions" in source
    assert "vote totals frozen" in source



def test_poll_close_discloses_persistence_failures_without_swallowing_cancellation():
    from calypsa.command_parity import poll_close_command
    from calypsa.prefix_commands import PrefixCommands

    prefix = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "poll-close"
    )
    for source in (
        inspect.getsource(poll_close_command.callback),
        inspect.getsource(prefix.callback),
    ):
        assert "except Exception:" in source
        assert "Poll closure could not be confirmed. Check the poll's frozen results before retrying." in source
        assert "close_poll(guild.id, poll_id, actor.id, counts)" in source


def test_poll_results_slash_defers_before_database_and_discord_io():
    from calypsa.command_parity import poll_results_command

    source = inspect.getsource(poll_results_command.callback)
    assert source.index("interaction.response.defer(ephemeral=True)") < source.index("_context(")
    assert '_context(interaction, already_deferred=True)' in source
    assert source.index("interaction.response.defer(ephemeral=True)") < source.index("db.session()")
    assert "interaction.followup.send(" in source
    assert "interaction.response.send_message(" not in source



def test_poll_creation_compensates_unrecorded_messages_in_both_interfaces():
    from calypsa.command_parity import poll_command
    from calypsa.prefix_commands import PrefixCommands

    prefix = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "poll"
    )
    slash_source = inspect.getsource(poll_command.callback)
    prefix_source = inspect.getsource(prefix.callback)
    for source in (slash_source, prefix_source):
        assert "mark_unconfirmed_poll_message(message, embed" in source
        assert "except asyncio.CancelledError:" in source
        assert "raise" in source
        assert "except Exception:" in source
        assert "Poll creation could not be confirmed. Check the channel before retrying." in source
        assert "Poll #{item.id} · Poll by {actor} · Ends" in source


def test_poll_creation_slash_defers_before_context_and_network_io():
    from calypsa.command_parity import poll_command

    source = inspect.getsource(poll_command.callback)
    assert source.index("interaction.response.defer(ephemeral=True)") < source.index("_context(")
    assert '_context(interaction, "community.poll", already_deferred=True)' in source
    assert source.index("interaction.response.defer(ephemeral=True)") < source.index("interaction.channel.send(")
    assert "interaction.followup.send(" in source
    assert "interaction.response.send_message(" not in source


def test_poll_message_compensation_helper_marks_unconfirmed_messages_without_deleting_them():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "src" / "calypsa" / "poll_message_utils.py").read_text()
    assert "Creation status unknown · Please disregard until verified" in source
    assert "message.clear_reactions()" in source
    assert "message.edit(embed=failed_embed" in source
    assert source.index("message.clear_reactions()") < source.index("message.edit(embed=failed_embed")
    assert "message.delete(" not in source


def test_poll_message_compensation_is_best_effort_for_unexpected_discord_errors():
    from pathlib import Path

    source = (Path(__file__).resolve().parents[1] / "src" / "calypsa" / "poll_message_utils.py").read_text()
    assert source.count("except Exception:") == 2
    assert "message.delete(" not in source



def test_poll_message_compensation_still_clears_reactions_if_footer_edit_fails():
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from calypsa.poll_message_utils import mark_unconfirmed_poll_message

    message = SimpleNamespace(
        clear_reactions=AsyncMock(),
        edit=AsyncMock(side_effect=RuntimeError("simulated Discord edit failure")),
    )
    embed = discord.Embed(title="Poll question")
    asyncio.run(mark_unconfirmed_poll_message(message, embed, channel_id=123))
    message.clear_reactions.assert_awaited_once()
    message.edit.assert_awaited_once()



def test_build_closed_poll_embeds_shows_frozen_totals_and_preserves_other_embed_content():
    from types import SimpleNamespace

    from calypsa.poll_message_utils import build_closed_poll_embeds

    original = discord.Embed(title="Community poll", description="Old option list")
    original.add_field(name="Context", value="Preserve this field", inline=False)
    original.set_footer(text="Original footer")
    second = discord.Embed(title="Additional information", description="Keep this embed")
    message = SimpleNamespace(embeds=[original, second])
    poll = SimpleNamespace(
        id=42,
        options=["First option", "Second option"],
        final_results=[5, 2],
    )

    embeds = build_closed_poll_embeds(message, poll, resolver_label="Moderator")

    assert embeds is not None
    assert len(embeds) == 2
    assert embeds[0].description == "1️⃣ First option — 5 vote(s)\n2️⃣ Second option — 2 vote(s)"
    assert "\\n" not in embeds[0].description
    assert embeds[0].fields[0].name == "Context"
    assert embeds[0].fields[0].value == "Preserve this field"
    assert embeds[0].footer.text == "Poll #42 · Closed by Moderator"
    assert embeds[1].title == "Additional information"
    assert original.description == "Old option list"
    assert original.footer.text == "Original footer"


def test_build_closed_poll_embeds_rejects_missing_or_inconsistent_frozen_results():
    from types import SimpleNamespace

    from calypsa.poll_message_utils import build_closed_poll_embeds

    message = SimpleNamespace(embeds=[discord.Embed(title="Poll")])
    missing = SimpleNamespace(id=1, options=["A"], final_results=None)
    inconsistent = SimpleNamespace(id=2, options=["A", "B"], final_results=[1])
    oversized = SimpleNamespace(id=3, options=[f"Option {i}" for i in range(11)], final_results=[0] * 11)
    assert build_closed_poll_embeds(message, missing, resolver_label="Staff") is None
    assert build_closed_poll_embeds(message, inconsistent, resolver_label="Staff") is None
    assert build_closed_poll_embeds(message, oversized, resolver_label="Staff") is None


def test_poll_close_updates_original_embed_after_durable_service_close_in_both_interfaces():
    from calypsa.command_parity import poll_close_command
    from calypsa.prefix_commands import PrefixCommands

    prefix = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "poll-close"
    )
    for source in (
        inspect.getsource(poll_close_command.callback),
        inspect.getsource(prefix.callback),
    ):
        assert source.index("close_poll(guild.id, poll_id, actor.id, counts)") < source.index("build_closed_poll_embeds(")
        assert "message.edit(embeds=embeds" in source
        assert "except Exception:" in source
        assert "resolver_label" in source



def test_ticket_queue_slash_command_defers_before_authorization_and_database_access():
    source = inspect.getsource(ticket_list.callback)
    assert source.index("await interaction.response.defer(ephemeral=True)") < source.index(
        '_context(interaction, "community.manage"'
    )
    assert "list_open_tickets_page(" in source
    assert "member.id if member is not None else None" in source
    assert "interaction.followup.send(embed=embed, ephemeral=True)" in source


def test_ticket_queue_prefix_command_is_permission_gated_and_uses_shared_service():
    from pathlib import Path

    source = (Path(__file__).parents[1] / "src/calypsa/prefix_commands.py").read_text(encoding="utf-8")
    start = source.index('async def ticket_list_prefix')
    end = source.index('@ticket_prefix.command(name="open")', start)
    block = source[start:end]
    assert '"community.manage"' in block
    assert "list_open_tickets_page(" in block
    assert "member.id if member is not None else None" in block
    assert "ticket list [limit] [page] [member]" in source
    assert "ticket panels [limit] [page] [status]" in source



def test_ticket_inventory_commands_expose_matching_bounded_page_arguments():
    from calypsa.prefix_commands import PrefixCommands

    slash = {command.name: command for command in ticket_group.commands}
    prefix = {command.name: command for command in PrefixCommands.ticket_prefix.commands}
    for name in ("panels", "list"):
        expected_parameters = ["limit", "page", "status"] if name == "panels" else ["limit", "page", "member"]
        assert [parameter.name for parameter in slash[name].parameters] == expected_parameters
        assert [parameter.name for parameter in prefix[name].clean_params.values()] == expected_parameters
        assert "Page number (1–1000)" in str(slash[name]._params["page"].description)
        if name == "list":
            assert "Only show tickets opened by this member" in str(slash[name]._params["member"].description)
        else:
            assert "Show all, active-only or inactive-only panels" in str(slash[name]._params["status"].description)
        assert "keep limit unchanged while paging" in str(slash[name]._params["page"].description)
        slash_source = inspect.getsource(slash[name].callback)
        prefix_source = inspect.getsource(prefix[name].callback)
        expected_method = "list_ticket_panels_page" if name == "panels" else "list_open_tickets_page"
        assert expected_method in slash_source and "has_more" in slash_source
        assert expected_method in prefix_source and "has_more" in prefix_source
        if name == "panels":
            assert "list_ticket_panels_page(" in slash_source and "status" in slash_source
            assert "list_ticket_panels_page(" in prefix_source and "status" in prefix_source
            assert "status=status" in slash_source
            assert "status=status" in prefix_source
        if name == "list":
            assert "if has_more and tickets" in slash_source
            assert "if has_more and tickets" in prefix_source
            assert "member.id if member is not None else None" in slash_source
            assert "member.id if member is not None else None" in prefix_source
            assert "member.mention" in slash_source
            assert "member.mention" in prefix_source



def test_ticket_finalize_prefix_and_slash_commands_require_staff_and_explicit_confirmation():
    import inspect
    from calypsa.prefix_commands import PrefixCommands
    from calypsa.ticket_finalization import TicketChannelFinalizationView

    prefix = {command.name: command for command in PrefixCommands.ticket_prefix.commands}
    slash = {command.name: command for command in ticket_group.commands}
    assert "finalize" in prefix and "finalize" in slash
    assert list(prefix["finalize"].clean_params) == ["ticket_id"]
    assert [parameter.name for parameter in slash["finalize"].parameters] == ["ticket_id"]
    assert "community.manage" in prefix["finalize"].help
    prefix_source = inspect.getsource(prefix["finalize"].callback)
    slash_source = inspect.getsource(ticket_finalize.callback)
    for source in (prefix_source, slash_source):
        assert "ticket_for_finalization" in source
        assert "TicketChannelFinalizationView" in source
        assert "Manage Channels" in source
        assert "community.manage" in source
    assert "actor.send(" in prefix_source
    assert "interaction.response.defer(ephemeral=True)" in slash_source
    assert "ephemeral=True" in slash_source
    view_source = inspect.getsource(TicketChannelFinalizationView)
    assert "interaction.user.id != self.actor_id" in view_source
    assert "self._resolved" in view_source
    assert "self.stop()" in view_source
    assert "channel.delete(" in view_source
    assert "ticket_channel_delete_retry_requested" in view_source
    assert "ticket_channel_delete_retry_failed" in view_source
    assert "confirmation_received" in view_source
    assert "asyncio.timeout(10)" in view_source
    assert "RBACService(session).check(subject, \"community.manage\")" in view_source
    assert "guild.fetch_member(self.actor_id)" in view_source


def test_ticket_history_prefix_and_slash_commands_match_and_remain_private():
    import inspect
    from calypsa.prefix_commands import PrefixCommands

    prefix = {command.name: command for command in PrefixCommands.ticket_prefix.commands}
    slash = {command.name: command for command in ticket_group.commands}
    assert "history" in prefix and "history" in slash
    assert [parameter.name for parameter in prefix["history"].clean_params.values()] == [
        "limit", "page", "member",
    ]
    assert [parameter.name for parameter in slash["history"].parameters] == [
        "limit", "page", "member",
    ]
    assert "community.manage" in prefix["history"].help
    slash_source = inspect.getsource(ticket_history_list.callback)
    prefix_source = inspect.getsource(prefix["history"].callback)
    for source in (slash_source, prefix_source):
        assert "list_closed_tickets_page" in source
        assert "format_closed_ticket_inventory" in source
        assert "member.id if member is not None else None" in source
    assert "interaction.response.defer(ephemeral=True)" in slash_source
    assert "interaction.followup.send" in slash_source



def test_ticket_stats_prefix_and_slash_commands_match_and_are_staff_only():
    import inspect
    from calypsa.prefix_commands import PrefixCommands

    prefix = {command.name: command for command in PrefixCommands.ticket_prefix.commands}
    slash = {command.name: command for command in ticket_group.commands}
    assert "stats" in prefix and "stats" in slash
    assert not prefix["stats"].clean_params
    assert not slash["stats"].parameters
    assert "community.manage" in prefix["stats"].help
    prefix_source = inspect.getsource(prefix["stats"].callback)
    slash_source = inspect.getsource(ticket_stats.callback)
    for source in (prefix_source, slash_source):
        assert "ticket_operations_summary" in source
        assert "format_ticket_operations_summary" in source
        assert "community.manage" in source
    assert "interaction.response.defer(ephemeral=True)" in slash_source
    assert "interaction.followup.send" in slash_source
