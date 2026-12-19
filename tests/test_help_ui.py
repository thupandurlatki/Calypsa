import discord

from calypsa.help_ui import HelpPaginator, build_help_pages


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
