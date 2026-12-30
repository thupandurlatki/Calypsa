"""Paginated, automatically generated help embeds for prefix and slash commands."""
from __future__ import annotations

import discord
from discord.ext import commands
from discord import app_commands


HELP_VIEW_TIMEOUT_SECONDS = 15 * 60  # Keep pagination controls active for 15 minutes of inactivity.


CATEGORY_LABELS = {
    "ping": "General", "status": "General", "help": "General",
    "serverinfo": "Info & Statistics", "userinfo": "Info & Statistics",
    "roleinfo": "Info & Statistics", "channelinfo": "Info & Statistics",
    "membercount": "Info & Statistics",
    "backup": "Backup & Recovery", "schedule": "Automation",
    "warn": "Moderation", "timeout": "Moderation", "mute-role": "Moderation", "kick": "Moderation",
    "ban": "Moderation", "softban": "Moderation", "massban": "Moderation", "massban-cancel": "Moderation", "massban-requests": "Moderation", "massban-inspect": "Moderation", "massban-review": "Moderation",
    "warnings": "Moderation", "case-note": "Moderation", "case-notes": "Moderation",
    "case": "Moderation", "modstats": "Moderation", "blacklist": "Moderation",
    "purge": "Channel Management", "lock": "Channel Management",
    "unlock": "Channel Management", "unlock-all": "Channel Management", "slowmode": "Channel Management",
    "lockdown": "Channel Management", "panic": "Channel Management",
    "role": "Role & Permission Management", "roles": "Role & Permission Management",
    "permissions": "Role & Permission Management", "perms": "Role & Permission Management",
    "permission-catalog": "Role & Permission Management",
    "audit": "Audit Logging", "automod": "Auto Moderation",
    "quarantine": "Member Security", "security": "Server Security",
    "community": "Community", "suggest": "Community", "report": "Community", "report-resolve": "Community",
    "invites": "Community", "invite-leaderboard": "Community",
    "poll": "Community", "poll-close": "Community", "poll-results": "Community", "afk": "Community",
    "giveaway": "Giveaways & Tickets", "ticket": "Giveaways & Tickets",
}


def _prefix_entries(bot: commands.Bot, prefix: str) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    def walk(command: commands.Command, parent: str = "") -> None:
        # Use defensive attribute access: extensions and custom command subclasses may
        # not expose every optional metadata attribute consistently.
        if getattr(command, "hidden", False):
            return
        qualified = str(getattr(command, "qualified_name", getattr(command, "name", "")))
        root_parent = getattr(command, "root_parent", None)
        category_key = getattr(root_parent, "name", None) or getattr(command, "name", "")
        category = CATEGORY_LABELS.get(category_key, "Other")
        usage = f"{prefix}{qualified}"
        signature = str(getattr(command, "signature", "") or "").strip()
        if signature:
            usage += f" {signature}"
        raw_description = getattr(command, "brief", None) or getattr(command, "help", None) or ""
        description = str(raw_description).strip().splitlines()
        line = f"`{usage}`" + (f" — {description[0]}" if description else "")
        sections.setdefault(category, []).append(line[:250])
        children = getattr(command, "commands", ())
        if isinstance(command, commands.Group):
            for child in sorted(children, key=lambda item: getattr(item, "name", "")):
                walk(child, qualified)
    for command in sorted(bot.commands, key=lambda item: item.name):
        walk(command)
    return sections


def _slash_entries(tree: app_commands.CommandTree) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    def walk(command, parent: str = "") -> None:
        qualified = f"{parent} {command.name}".strip()
        root = qualified.split(" ", 1)[0]
        category = CATEGORY_LABELS.get(root, "Other")
        usage = f"/{qualified}"
        description = (getattr(command, "description", "") or "").strip().splitlines()[0]
        sections.setdefault(category, []).append(
            f"`{usage}`" + (f" — {description}" if description else "")
        )
        if isinstance(command, app_commands.Group):
            for child in sorted(command.commands, key=lambda item: item.name):
                walk(child, qualified)
    for command in sorted(tree.get_commands(), key=lambda item: item.name):
        walk(command)
    return sections


def build_help_pages(title: str, description: str, sections: dict[str, list[str]]) -> list[discord.Embed]:
    # Discord embeds have strict per-field limits; keep each page comfortably below them.
    pages: list[discord.Embed] = []
    current: list[tuple[str, str]] = []
    for category, lines in sections.items():
        if not lines:
            continue
        chunks: list[str] = []
        batch: list[str] = []
        size = 0
        for line in lines:
            line_size = len(line) + (1 if batch else 0)
            if batch and size + line_size > 950:
                chunks.append("\n".join(batch))
                batch, size = [], 0
            batch.append(line)
            size += len(line) + (1 if len(batch) > 1 else 0)
        if batch:
            chunks.append("\n".join(batch))
        for index, chunk in enumerate(chunks):
            label = category if index == 0 else f"{category} (continued)"
            if len(current) >= 5:
                pages.append(_make_embed(title, description, current))
                current = []
            current.append((label, chunk))
    if current or not pages:
        pages.append(_make_embed(title, description, current))
    total = len(pages)
    for index, embed in enumerate(pages, 1):
        embed.set_footer(text=f"Page {index}/{total} • Use the command picker for slash-command options.")
    return pages


def prefix_help_pages(bot: commands.Bot, prefix: str) -> list[discord.Embed]:
    sections = _prefix_entries(bot, prefix)
    description = f"Prefix: `{prefix}` • Use `{prefix}help <command>` for details. All registered prefix commands are listed below."
    return build_help_pages("Calypsa • Prefix Commands", description, sections)


def slash_help_pages(tree: app_commands.CommandTree, prefix: str) -> list[discord.Embed]:
    sections = _slash_entries(tree)
    description = f"Use the slash-command picker for options. Prefix commands use `{prefix}` • `{prefix}help` lists prefix commands."
    return build_help_pages("Calypsa • Slash Commands", description, sections)


def _make_embed(title: str, description: str, fields: list[tuple[str, str]]) -> discord.Embed:
    embed = discord.Embed(title=title, description=description, color=discord.Color.blurple())
    for name, value in fields:
        embed.add_field(name=name, value=value or "No commands.", inline=False)
    return embed


class HelpPaginator(discord.ui.View):
    def __init__(self, pages: list[discord.Embed], owner_id: int):
        super().__init__(timeout=HELP_VIEW_TIMEOUT_SECONDS)
        self.pages = pages
        self.owner_id = owner_id
        self.index = 0
        self.message: discord.Message | None = None
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        self.previous.disabled = self.index == 0
        self.next.disabled = self.index >= len(self.pages) - 1

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("Only the person who opened this help page can control it.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Previous", style=discord.ButtonStyle.secondary, emoji="◀")
    async def previous(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.index = max(0, self.index - 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)

    @discord.ui.button(label="Next", style=discord.ButtonStyle.primary, emoji="▶")
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        self.index = min(len(self.pages) - 1, self.index + 1)
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.pages[self.index], view=self)

    async def on_timeout(self) -> None:
        for child in self.children:
            if isinstance(child, discord.ui.Button):
                child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(view=self)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                pass
