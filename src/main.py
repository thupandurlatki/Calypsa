"""Calypsa Discord bot entry point."""
from __future__ import annotations

import asyncio
import logging
import sys

from calypsa.bot import CalypsaBot
from calypsa.config import Settings
from calypsa.postgres_backups import run_backup_scheduler


def configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        handlers=[logging.StreamHandler(sys.stdout)],
    )


async def run() -> None:
    settings = Settings.from_env()
    configure_logging(settings.log_level)
    bot = CalypsaBot(settings)
    backup_task = asyncio.create_task(run_backup_scheduler(settings.database_url), name="calypsa-postgres-backups")
    try:
        async with bot:
            await bot.start(settings.discord_token)
    finally:
        backup_task.cancel()
        try:
            await backup_task
        except asyncio.CancelledError:
            pass


def main() -> None:
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logging.getLogger("calypsa").info("Shutdown requested.")
    except Exception:
        logging.getLogger("calypsa").exception("Calypsa failed to start.")
        raise


if __name__ == "__main__":
    main()
