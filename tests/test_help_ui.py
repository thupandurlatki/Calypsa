import discord
from discord.ext import commands

from calypsa.help_ui import HelpPaginator, build_help_pages, prefix_help_pages


def test_help_pages_include_every_command_and_split_long_lists():
    commands = [f"` ;command-{index} <argument>` — Example command" for index in range(180)]
    pages = build_help_pages("Calypsa Help", "All commands", {"Utilities": commands})
    assert len(pages) > 1
    rendered = "\n".join(field.value for page in pages for field in page.fields)
    for command in commands:
        assert command in rendered
    assert pages[0].footer.text.startswith("Page 1/")


def test_help_paginator_has_previous_and_next_controls():
    pages = build_help_pages("Calypsa Help", "All commands", {"Utilities": ["` ;ping`"]})
    view = HelpPaginator(pages, owner_id=123)
    assert view.previous.disabled is True
    assert view.next.disabled is True
    assert view.owner_id == 123



def test_prefix_help_discovers_root_and_nested_commands():
    bot = commands.Bot(command_prefix=";", intents=discord.Intents.none(), help_command=None)

    async def ping(ctx):
        pass

    async def automod(ctx):
        pass

    group = commands.Group(automod, name="automod", invoke_without_command=True)

    async def actions(ctx):
        pass

    group.add_command(commands.Command(actions, name="actions"))
    bot.add_command(commands.Command(ping, name="ping"))
    bot.add_command(group)

    pages = prefix_help_pages(bot, ";")
    rendered = "\\n".join(field.value for page in pages for field in page.fields)
    assert "`;ping`" in rendered
    assert "`;automod actions`" in rendered


def test_scheduler_health_is_discoverable_in_prefix_and_slash_help():
    from types import SimpleNamespace

    import discord
    from calypsa.help_ui import CATEGORY_LABELS, prefix_help_pages, slash_help_pages
    from calypsa.prefix_commands import PrefixCommands
    from calypsa.command_parity import register_parity_commands

    assert CATEGORY_LABELS["schedule"] == "Automation"

    prefix_bot = SimpleNamespace(commands=[PrefixCommands.schedule_prefix])
    prefix_pages = prefix_help_pages(prefix_bot, ";")
    prefix_rendered = "\\n".join(
        field.value for page in prefix_pages for field in page.fields
    )
    assert "`;schedule health`" in prefix_rendered
    assert "`;schedule retry <job_id> <confirmation> [note]`" in prefix_rendered

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    register_parity_commands(tree)
    slash_pages = slash_help_pages(tree, ";")
    slash_rendered = "\\n".join(
        field.value for page in slash_pages for field in page.fields
    )
    assert "`/schedule health`" in slash_rendered
    assert "`/schedule retry`" in slash_rendered

def test_role_permission_command_is_discoverable_in_slash_help():
    from calypsa.help_ui import CATEGORY_LABELS, slash_help_pages
    from calypsa.command_parity import register_parity_commands

    assert CATEGORY_LABELS["role"] == "Role & Permission Management"
    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    from calypsa.bot import role_group as core_role_group

    tree.add_command(core_role_group)
    register_parity_commands(tree)
    pages = slash_help_pages(tree, ";")
    rendered = "\\n".join(field.value for page in pages for field in page.fields)
    assert "`/role permission`" in rendered



def test_runtime_status_is_discoverable_in_dynamic_prefix_and_slash_help():
    from types import SimpleNamespace
    from calypsa.bot import status_command
    from calypsa.help_ui import prefix_help_pages, slash_help_pages
    from calypsa.prefix_commands import PrefixCommands
    from calypsa.command_parity import register_parity_commands

    prefix_bot = SimpleNamespace(commands=[PrefixCommands.status_prefix])
    prefix_pages = prefix_help_pages(prefix_bot, ";")
    prefix_rendered = "\\n".join(field.value for page in prefix_pages for field in page.fields)
    assert "`;status`" in prefix_rendered

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    tree.add_command(status_command)
    register_parity_commands(tree)
    slash_pages = slash_help_pages(tree, ";")
    slash_rendered = "\\n".join(field.value for page in slash_pages for field in page.fields)
    assert "`/status`" in slash_rendered



def test_global_lockdown_help_explains_its_bulk_permission():
    from types import SimpleNamespace

    from calypsa.prefix_commands import PrefixCommands

    bot = SimpleNamespace(commands=[PrefixCommands.lockdown_prefix])
    pages = prefix_help_pages(bot, ";")
    rendered = "\\n".join(
        field.value for page in pages for field in page.fields
    )
    assert "`;lockdown" in rendered
    assert "channels.lockdown" in rendered
    assert "channels.slowmode" not in rendered
    assert "full" in rendered
    assert "slow [seconds]" in rendered
    assert "disable" in rendered


def test_slash_lockdown_modes_are_explained_in_dynamic_help():
    from calypsa.bot import lockdown_command
    from calypsa.help_ui import slash_help_pages

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    tree.add_command(lockdown_command)
    pages = slash_help_pages(tree, ";")
    rendered = "\\n".join(
        field.value for page in pages for field in page.fields
    )
    assert "`/lockdown`" in rendered
    assert "full" in rendered
    assert "slow" in rendered
    assert "disable" in rendered
    assert "no confirmation prompt" in rendered


def test_permission_catalog_appears_in_role_permission_help_category():
    from types import SimpleNamespace

    from calypsa.bot import permission_catalog_command
    from calypsa.help_ui import CATEGORY_LABELS, prefix_help_pages, slash_help_pages
    from calypsa.prefix_commands import PrefixCommands

    assert CATEGORY_LABELS["permission-catalog"] == "Role & Permission Management"
    prefix_bot = SimpleNamespace(commands=[PrefixCommands.permission_catalog_prefix])
    prefix_pages = prefix_help_pages(prefix_bot, ";")
    prefix_fields = [
        field for page in prefix_pages for field in page.fields
        if field.name == "Role & Permission Management"
    ]
    assert prefix_fields
    assert "`;permission-catalog [page=1]`" in prefix_fields[0].value

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    tree.add_command(permission_catalog_command)
    slash_pages = slash_help_pages(tree, ";")
    slash_fields = [
        field for page in slash_pages for field in page.fields
        if field.name == "Role & Permission Management"
    ]
    assert slash_fields
    assert "`/permission-catalog`" in slash_fields[0].value

def test_invite_tracker_commands_are_discoverable_in_community_help():
    from types import SimpleNamespace

    from calypsa.command_parity import invite_leaderboard_command, invite_stats_command
    from calypsa.help_ui import CATEGORY_LABELS, prefix_help_pages, slash_help_pages
    from calypsa.prefix_commands import PrefixCommands

    assert CATEGORY_LABELS["invites"] == "Community"
    assert CATEGORY_LABELS["invite-leaderboard"] == "Community"

    names = {"invites", "invite-leaderboard"}
    prefix_commands = [
        command for command in PrefixCommands.__cog_commands__
        if command.name in names
    ]
    prefix_pages = prefix_help_pages(SimpleNamespace(commands=prefix_commands), ";")
    prefix_fields = [
        field for page in prefix_pages for field in page.fields
        if field.name == "Community"
    ]
    assert prefix_fields
    prefix_rendered = "\\n".join(field.value for field in prefix_fields)
    assert "`;invites" in prefix_rendered
    assert "`;invite-leaderboard" in prefix_rendered

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    tree.add_command(invite_stats_command)
    tree.add_command(invite_leaderboard_command)
    slash_pages = slash_help_pages(tree, ";")
    slash_fields = [
        field for page in slash_pages for field in page.fields
        if field.name == "Community"
    ]
    assert slash_fields
    slash_rendered = "\\n".join(field.value for field in slash_fields)
    assert "`/invites" in slash_rendered
    assert "`/invite-leaderboard" in slash_rendered


def test_info_commands_are_discoverable_in_prefix_and_slash_help():
    from types import SimpleNamespace

    from calypsa.command_parity import register_parity_commands
    from calypsa.help_ui import CATEGORY_LABELS, prefix_help_pages, slash_help_pages
    from calypsa.prefix_commands import PrefixCommands

    names = {"serverinfo", "userinfo", "roleinfo", "channelinfo", "membercount"}
    assert all(CATEGORY_LABELS[name] == "Info & Statistics" for name in names)
    prefix_commands = [
        command for command in PrefixCommands.__cog_commands__
        if command.name in names
    ]
    prefix_pages = prefix_help_pages(SimpleNamespace(commands=prefix_commands), ";")
    prefix_text = "\n".join(
        f"{field.name}\n{field.value}"
        for page in prefix_pages for field in page.fields
    )
    for name in names:
        assert f"`;{name}" in prefix_text

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    register_parity_commands(tree)
    slash_pages = slash_help_pages(tree, ";")
    slash_text = "\n".join(
        f"{field.name}\n{field.value}"
        for page in slash_pages for field in page.fields
    )
    for name in names:
        assert f"`/{name}" in slash_text


def test_persistent_role_management_is_discoverable_through_roles_help():
    from calypsa.command_parity import roles_group
    from calypsa.prefix_commands import PrefixCommands

    prefix_group = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "roles" and command.parent is None
    )
    prefix_persist = next(command for command in prefix_group.commands if command.name == "persist")
    slash_persist = next(command for command in roles_group.commands if command.name == "persist")
    prefix_snapshots = next(command for command in prefix_group.commands if command.name == "snapshots")
    slash_snapshots = next(command for command in roles_group.commands if command.name == "snapshots")
    assert {command.name for command in prefix_persist.commands} == {"add", "remove", "list"}
    assert {command.name for command in slash_persist.commands} == {"add", "remove", "list"}
    assert {command.name for command in prefix_snapshots.commands} == {"status", "enable", "disable", "clear"}
    assert {command.name for command in slash_snapshots.commands} == {"status", "enable", "disable", "clear"}


def test_report_resolution_command_is_discoverable_in_community_help():
    from types import SimpleNamespace

    from calypsa.command_parity import report_resolve_command
    from calypsa.help_ui import CATEGORY_LABELS, prefix_help_pages, slash_help_pages
    from calypsa.prefix_commands import PrefixCommands

    assert CATEGORY_LABELS["report-resolve"] == "Community"
    prefix_command = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "report-resolve"
    )
    prefix_pages = prefix_help_pages(SimpleNamespace(commands=[prefix_command]), ";")
    prefix_fields = [
        field for page in prefix_pages for field in page.fields
        if field.name == "Community"
    ]
    assert prefix_fields
    prefix_rendered = "\\n".join(field.value for field in prefix_fields)
    assert ";report-resolve" in prefix_rendered
    assert "Resolve a staff member report" in prefix_rendered
    assert "requires community.manage" in prefix_rendered

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    tree.add_command(report_resolve_command)
    slash_pages = slash_help_pages(tree, ";")
    slash_fields = [
        field for page in slash_pages for field in page.fields
        if field.name == "Community"
    ]
    assert slash_fields
    slash_rendered = "\\n".join(field.value for field in slash_fields)
    assert "/report-resolve" in slash_rendered
    assert "requires community.manage" in slash_rendered


def test_poll_closure_command_is_discoverable_in_community_help():
    from types import SimpleNamespace

    from calypsa.command_parity import poll_close_command
    from calypsa.help_ui import CATEGORY_LABELS, prefix_help_pages, slash_help_pages
    from calypsa.prefix_commands import PrefixCommands

    assert CATEGORY_LABELS["poll-close"] == "Community"
    prefix_command = next(
        command for command in PrefixCommands.__cog_commands__
        if command.name == "poll-close"
    )
    prefix_pages = prefix_help_pages(SimpleNamespace(commands=[prefix_command]), ";")
    prefix_rendered = "\\\\n".join(
        field.value for page in prefix_pages for field in page.fields
        if field.name == "Community"
    )
    assert ";poll-close" in prefix_rendered
    assert "requires community.poll" in prefix_rendered

    client = discord.Client(intents=discord.Intents.none())
    tree = discord.app_commands.CommandTree(client)
    tree.add_command(poll_close_command)
    slash_pages = slash_help_pages(tree, ";")
    slash_rendered = "\\\\n".join(
        field.value for page in slash_pages for field in page.fields
        if field.name == "Community"
    )
    assert "/poll-close" in slash_rendered
    assert "requires community.poll" in slash_rendered
