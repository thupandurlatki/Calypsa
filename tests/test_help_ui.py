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


def test_scheduler_health_is_mapped_to_automation_help_category():
    from calypsa.help_ui import CATEGORY_LABELS
    from calypsa.prefix_commands import PrefixCommands
    from calypsa.command_parity import schedule_group

    assert CATEGORY_LABELS["schedule"] == "Automation"
    assert "health" in {command.name for command in PrefixCommands.schedule_prefix.commands}
    assert "health" in {command.name for command in schedule_group.commands}
