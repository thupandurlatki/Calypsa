from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import discord

from calypsa.info_commands import (
    channel_info_embed,
    member_count_embed,
    role_info_embed,
    server_info_embed,
    user_info_embed,
)


NOW = datetime(2026, 12, 27, 4, 0, tzinfo=UTC)


class FakeRole:
    def __init__(self, role_id: int, name: str, position: int, *, default: bool = False):
        self.id = role_id
        self.name = name
        self.position = position
        self.mention = f"<@&{role_id}>"
        self.color = discord.Color.blue()
        self.managed = False
        self.hoist = True
        self.mentionable = False
        self.created_at = NOW
        self.permissions = discord.Permissions(manage_messages=True, view_channel=True)
        self.members = []
        self.icon = None
        self._default = default

    def is_default(self) -> bool:
        return self._default


def test_server_info_embed_contains_counts_owner_and_creation_time():
    owner = SimpleNamespace(mention="<@100>")
    guild = SimpleNamespace(
        id=123,
        name="Example Guild",
        owner_id=100,
        owner=owner,
        member_count=42,
        roles=[FakeRole(123, "@everyone", 0, default=True), FakeRole(124, "Staff", 1)],
        text_channels=[1, 2],
        voice_channels=[3],
        stage_channels=[],
        forum_channels=[],
        categories=[4],
        premium_subscription_count=5,
        premium_tier=2,
        verification_level=SimpleNamespace(name="high"),
        created_at=NOW,
        features=["COMMUNITY"],
        icon=None,
    )
    embed = server_info_embed(guild)
    values = {field.name: field.value for field in embed.fields}
    assert embed.title.endswith("Example Guild")
    assert values["Owner"] == "<@100>"
    assert values["Members"] == "42"
    assert "Text: 2" in values["Channels"]
    assert values["Roles"] == "1"
    assert "Level 2" in values["Boosts"]


def test_user_role_and_channel_info_embeds_include_scoped_metadata():
    everyone = FakeRole(1, "@everyone", 0, default=True)
    staff = FakeRole(2, "Staff", 2)
    guild = SimpleNamespace(id=123)
    member = SimpleNamespace(
        id=10,
        display_name="Alice",
        name="alice",
        bot=False,
        color=discord.Color.blue(),
        created_at=NOW,
        joined_at=NOW,
        roles=[everyone, staff],
        top_role=staff,
        display_avatar=SimpleNamespace(url="https://example.invalid/avatar.png"),
        guild=guild,
    )
    user_embed = user_info_embed(member)
    user_fields = {field.name: field.value for field in user_embed.fields}
    assert user_fields["Username"] == "alice"
    assert user_fields["Bot account"] == "No"
    assert user_fields["Roles (1)"] == staff.mention

    role_embed = role_info_embed(staff)
    role_fields = {field.name: field.value for field in role_embed.fields}
    assert role_fields["Position"] == "2"
    assert "Manage Messages" in role_fields["Enabled permissions (2)"]

    channel = SimpleNamespace(
        id=77,
        name="general",
        type=discord.ChannelType.text,
        position=3,
        category=None,
        created_at=NOW,
        topic="Announcements and discussion",
        slowmode_delay=5,
        nsfw=False,
        overwrites={},
    )
    channel_embed = channel_info_embed(channel)
    channel_fields = {field.name: field.value for field in channel_embed.fields}
    assert channel_fields["Type"] == "Text"
    assert channel_fields["Topic"] == "Announcements and discussion"
    assert channel_fields["Slowmode"] == "5 second(s)"


def test_member_count_embed_only_shows_cached_splits_when_guild_is_chunked():
    guild = SimpleNamespace(
        id=123,
        name="Example Guild",
        member_count=3,
        chunked=True,
        members=[
            SimpleNamespace(bot=False),
            SimpleNamespace(bot=False),
            SimpleNamespace(bot=True),
        ],
    )
    embed = member_count_embed(guild)
    fields = {field.name: field.value for field in embed.fields}
    assert "**Total members:** 3" in embed.description
    assert fields["Cached humans"] == "2"
    assert fields["Cached bots"] == "1"


def test_member_count_embed_does_not_guess_cached_human_or_bot_totals():
    guild = SimpleNamespace(
        id=123,
        name="Example Guild",
        member_count=99,
        chunked=False,
        members=[SimpleNamespace(bot=True)],
    )
    embed = member_count_embed(guild)
    assert "**Total members:** 99" in embed.description
    assert all("Cached" not in field.name for field in embed.fields)
