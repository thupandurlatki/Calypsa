"""Shared embed builders for read-only Discord server information commands."""
from __future__ import annotations

from datetime import UTC, datetime

import discord


def _timestamp(value: datetime | None) -> str:
    if value is None:
        return "Not available"
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return f"{discord.utils.format_dt(value, style='F')} ({discord.utils.format_dt(value, style='R')})"


def _field(embed: discord.Embed, name: str, value: object, *, inline: bool = False) -> None:
    text = str(value)
    embed.add_field(name=name[:256], value=(text[:1021] + "…") if len(text) > 1024 else (text or "—"), inline=inline)


def server_info_embed(guild: discord.Guild) -> discord.Embed:
    """Build a compact server profile from Discord's current guild metadata."""
    owner = getattr(guild, "owner", None)
    owner_text = owner.mention if owner is not None else f"<@{guild.owner_id}>"
    text_channels = len(getattr(guild, "text_channels", ()))
    voice_channels = len(getattr(guild, "voice_channels", ()))
    stage_channels = len(getattr(guild, "stage_channels", ()))
    forum_channels = len(getattr(guild, "forum_channels", ()))
    categories = len(getattr(guild, "categories", ()))
    roles = max(0, len(getattr(guild, "roles", ())) - 1)
    member_count = getattr(guild, "member_count", None)
    boost_count = getattr(guild, "premium_subscription_count", None)
    boost_tier = getattr(guild, "premium_tier", None)
    verification = getattr(getattr(guild, "verification_level", None), "name", "unknown")
    channels_text = (
        f"Text: {text_channels} · Voice: {voice_channels} · Stage: {stage_channels}\n"
        f"Forum: {forum_channels} · Categories: {categories}"
    )
    embed = discord.Embed(
        title=f"Server information · {discord.utils.escape_markdown(guild.name)}",
        color=discord.Color.blurple(),
        description=f"Server ID: `{guild.id}`",
    )
    _field(embed, "Owner", owner_text, inline=True)
    _field(embed, "Members", f"{member_count:,}" if member_count is not None else "Unavailable", inline=True)
    _field(embed, "Roles", roles, inline=True)
    _field(embed, "Channels", channels_text)
    _field(embed, "Boosts", f"{boost_count if boost_count is not None else 'Unavailable'} · Level {boost_tier if boost_tier is not None else 'Unavailable'}", inline=True)
    _field(embed, "Verification", str(verification).replace("_", " ").title(), inline=True)
    _field(embed, "Created", _timestamp(getattr(guild, "created_at", None)))
    features = list(getattr(guild, "features", ()) or ())
    if features:
        _field(embed, "Enabled features", ", ".join(feature.replace("_", " ").title() for feature in features[:12]))
    icon = getattr(guild, "icon", None)
    if icon is not None:
        embed.set_thumbnail(url=icon.url)
    embed.set_footer(text=f"Guild ID: {guild.id}")
    return embed


def user_info_embed(member: discord.Member) -> discord.Embed:
    """Build a member profile without exposing tokens or private account data."""
    embed = discord.Embed(
        title=f"User information · {discord.utils.escape_markdown(member.display_name)}",
        color=member.color if member.color.value else discord.Color.blurple(),
        description=f"User ID: `{member.id}`",
    )
    _field(embed, "Username", f"{member.name}", inline=True)
    _field(embed, "Bot account", "Yes" if member.bot else "No", inline=True)
    _field(embed, "Account created", _timestamp(member.created_at))
    _field(embed, "Joined this server", _timestamp(member.joined_at))
    roles = sorted((role for role in member.roles if not role.is_default()), key=lambda role: role.position, reverse=True)
    role_text = ", ".join(role.mention for role in roles[:15]) if roles else "No additional roles"
    if len(roles) > 15:
        role_text += f" · and {len(roles) - 15} more"
    _field(embed, f"Roles ({len(roles)})", role_text)
    avatar = getattr(member, "display_avatar", None)
    if avatar is not None:
        embed.set_thumbnail(url=avatar.url)
    embed.set_footer(text=f"Top role: {member.top_role.name}")
    return embed


def role_info_embed(role: discord.Role) -> discord.Embed:
    """Build role details; member totals are explicitly labelled as cache counts."""
    permissions = [
        name.replace("_", " ").title()
        for name, enabled in role.permissions
        if enabled
    ]
    embed = discord.Embed(
        title=f"Role information · {discord.utils.escape_markdown(role.name)}",
        color=role.color if role.color.value else discord.Color.blurple(),
        description=f"Role ID: `{role.id}`",
    )
    _field(embed, "Position", role.position, inline=True)
    _field(embed, "Cached members", len(role.members), inline=True)
    _field(embed, "Managed", "Yes" if role.managed else "No", inline=True)
    _field(embed, "Hoisted", "Yes" if role.hoist else "No", inline=True)
    _field(embed, "Mentionable", "Yes" if role.mentionable else "No", inline=True)
    _field(embed, "Created", _timestamp(role.created_at))
    permission_text = ", ".join(permissions[:18]) if permissions else "No special permissions"
    if len(permissions) > 18:
        permission_text += f" · and {len(permissions) - 18} more"
    _field(embed, f"Enabled permissions ({len(permissions)})", permission_text)
    icon = getattr(role, "icon", None)
    if icon is not None:
        embed.set_thumbnail(url=icon.url)
    return embed


def channel_info_embed(channel: discord.abc.GuildChannel) -> discord.Embed:
    """Build channel metadata that works for text, voice, stage, forum and category channels."""
    channel_type = getattr(getattr(channel, "type", None), "name", channel.__class__.__name__)
    category = getattr(channel, "category", None)
    embed = discord.Embed(
        title=f"Channel information · {discord.utils.escape_markdown(channel.name)}",
        color=discord.Color.blurple(),
        description=f"Channel ID: `{channel.id}`",
    )
    _field(embed, "Type", str(channel_type).replace("_", " ").title(), inline=True)
    _field(embed, "Position", getattr(channel, "position", "Unavailable"), inline=True)
    _field(embed, "Category", category.name if category is not None else "None", inline=True)
    _field(embed, "Created", _timestamp(getattr(channel, "created_at", None)))
    topic = getattr(channel, "topic", None)
    if topic:
        _field(embed, "Topic", topic)
    slowmode = getattr(channel, "slowmode_delay", None)
    if slowmode is not None:
        _field(embed, "Slowmode", f"{slowmode} second(s)", inline=True)
    bitrate = getattr(channel, "bitrate", None)
    if bitrate is not None:
        _field(embed, "Bitrate", f"{bitrate // 1000} kbps", inline=True)
    user_limit = getattr(channel, "user_limit", None)
    if user_limit is not None:
        _field(embed, "User limit", user_limit or "Unlimited", inline=True)
    nsfw = getattr(channel, "nsfw", None)
    if nsfw is not None:
        _field(embed, "Age restricted", "Yes" if nsfw else "No", inline=True)
    overwrites = getattr(channel, "overwrites", None)
    if overwrites is not None:
        _field(embed, "Permission overwrites", len(overwrites), inline=True)
    return embed


def member_count_embed(guild: discord.Guild) -> discord.Embed:
    """Show the authoritative gateway member total and only use cached splits when chunked."""
    total = getattr(guild, "member_count", None)
    embed = discord.Embed(
        title=f"Member count · {discord.utils.escape_markdown(guild.name)}",
        color=discord.Color.blurple(),
        description=f"**Total members:** {total:,}" if total is not None else "Discord has not supplied a member total yet.",
    )
    if getattr(guild, "chunked", False):
        members = list(getattr(guild, "members", ()))
        bots = sum(1 for member in members if member.bot)
        humans = len(members) - bots
        _field(embed, "Cached humans", humans, inline=True)
        _field(embed, "Cached bots", bots, inline=True)
    embed.set_footer(text=f"Guild ID: {guild.id}")
    return embed
