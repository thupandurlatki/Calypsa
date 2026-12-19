"""Discord client and application lifecycle."""
from __future__ import annotations
import logging
import discord
from discord import app_commands
from discord.ext import commands
from calypsa.config import Settings
from calypsa.database import Database

log = logging.getLogger(__name__)

class CalypsaBot(commands.Bot):
    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.guilds = True
        intents.members = True
        intents.message_content = True
        super().__init__(
            command_prefix=commands.when_mentioned_or(settings.command_prefix),
            intents=intents,
            help_command=None,
            allowed_mentions=discord.AllowedMentions(everyone=False, roles=False, users=True, replied_user=False),
        )
        self.settings = settings
        self.database: Database | None = None

    async def setup_hook(self) -> None:
        """Initialize infrastructure before synchronizing application commands."""
        if self.settings.database_url:
            self.database = Database(
                self.settings.database_url,
                pool_size=self.settings.db_pool_size,
                max_overflow=self.settings.db_max_overflow,
                pool_timeout=self.settings.db_pool_timeout,
            )
            await self.database.check_connection()
            log.info("Database connection established.")
        else:
            log.warning("DATABASE_URL is not configured; persistence is disabled.")
        register_core_commands(self)
        if self.settings.dev_guild_id:
            guild = discord.Object(id=self.settings.dev_guild_id)
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
            log.info("Synchronized %d development commands.", len(synced))
        else:
            synced = await self.tree.sync()
            log.info("Synchronized %d global commands.", len(synced))

    async def on_ready(self) -> None:
        if self.user is None:
            log.warning("Discord connection established without a resolved bot user.")
            return
        log.info("Logged in as %s (ID: %s).", self.user, self.user.id)
        log.info("Connected to %d guild(s).", len(self.guilds))

    async def on_command_error(self, ctx: commands.Context[commands.Bot], error: commands.CommandError) -> None:
        log.error("Prefix command failed: %s", error, exc_info=error)
        await ctx.send("An unexpected error occurred while executing that command.")

    async def close(self) -> None:
        log.info("Closing Calypsa services.")
        try:
            if self.database is not None:
                await self.database.dispose()
        finally:
            await super().close()

@app_commands.command(name="ping", description="Check whether Calypsa is responsive.")
async def ping(interaction: discord.Interaction) -> None:
    latency_ms = round(interaction.client.latency * 1000)
    await interaction.response.send_message(f"Pong! Gateway latency: **{latency_ms} ms**", ephemeral=True)

def register_core_commands(bot: CalypsaBot) -> None:
    bot.tree.add_command(ping)
